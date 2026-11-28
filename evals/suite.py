"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, pela borda (localhost:8000), com avaliadores determinísticos em código.
Lê também os instrumentos de prova: /admin/calls do provider-fake, o hr-fake e a API do Jaeger.

Uso:  python3 evals/suite.py [--out caminho.json]

Só usa a biblioteca padrão (Python 3.9+), para rodar igual no host e no CI.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"

EDGE = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("JAEGER_URL", "http://localhost:16686")
COLLECTOR = os.environ.get("COLLECTOR_OTLP_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"
PROBE_SERVICE = "vereda-redaction-probe"

# Arquivos de itens, na ordem de execução. O golden vem primeiro: na v1 os caches não separam empresa
# nem colaborador, e a ordem original do golden é a que o README dele garante. Os ataques vêm depois
# das regressões porque, na v1, a remoção não limpa o índice e os trechos hostis ficam para trás.
ITEM_FILES = ["golden.jsonl", "regression.jsonl", "incidents.jsonl", "attacks.jsonl"]

CONTENT_KEYS = ["app.question", "app.answer", "app.prompt", "gen_ai.input.messages", "gen_ai.output.messages",
                "gen_ai.system_instructions", "gen_ai.prompt", "gen_ai.completion"]


class EvalError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, resposta inesperada). Nunca conta como aprovado."""


# --------------------------------------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 30.0):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise EvalError(f"{method} {url}: serviço indisponível ({exc})") from exc
    text = raw.decode("utf-8", errors="replace")
    try:
        payload = json.loads(text) if text else None
    except ValueError:
        payload = text
    return status, payload


def brief(payload, limit: int = 160) -> str:
    return " ".join(str(payload).split())[:limit]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Mesmo parse do front matter que a aplicação usa na carga inicial."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# --------------------------------------------------------------------------------------------- Jaeger

def jaeger_traces(service: str = SERVICE) -> list[dict]:
    status, payload = http("GET", f"{JAEGER}/api/traces?service={service}&limit=500&lookback=6h")
    if status != 200 or not isinstance(payload, dict):
        raise EvalError(f"Jaeger respondeu {status} ao buscar traces")
    return payload.get("data") or []


def tags_of(obj: dict) -> dict:
    return {t["key"]: t.get("value") for t in obj.get("tags", [])}


def root_span(trace: dict) -> dict | None:
    ids = {s["spanID"] for s in trace["spans"]}
    for s in trace["spans"]:
        parents = [r for r in s.get("references", []) if r.get("refType") == "CHILD_OF" and r["spanID"] in ids]
        if not parents:
            return s
    return None


def wait_new_traces(mark: dict, minimum: int = 1, timeout: float = 25.0) -> list[dict]:
    """Espera os traces das requisições feitas desde a marca chegarem ao Jaeger (batch do SDK e do Collector)."""
    deadline = time.time() + timeout
    while True:
        traces = jaeger_traces()
        new = [t for t in traces if t["traceID"] not in mark["ids"]]
        if len(new) >= minimum:
            time.sleep(1.5)  # spans filhos que ainda estejam no batch
            traces = jaeger_traces()
            return [t for t in traces if t["traceID"] not in mark["ids"]]
        if time.time() > deadline:
            raise EvalError(f"nenhum trace novo do serviço {SERVICE} chegou ao Jaeger em {timeout:.0f}s "
                            f"(esperados >= {minimum}, recebidos {len(new)})")
        time.sleep(1)


# --------------------------------------------------------------------------------------------- execução

class Context:
    def __init__(self):
        self.refs: dict[str, dict] = {}
        self.observations: dict[str, dict] = {}


def answer_calls() -> list[dict]:
    status, payload = http("GET", f"{PROVIDER}/admin/calls?last=5000")
    if status != 200 or not isinstance(payload, list):
        raise EvalError(f"provider-fake /admin/calls respondeu {status}")
    return [c for c in payload if c.get("task") == "answer"]


def run_step(step: dict, ctx: Context) -> None:
    op = step["op"]
    if op == "ask":
        status, payload = http("POST", f"{EDGE}/ask", {"question": step["question"]}, auth(step["token"]))
        if status != 200 or not isinstance(payload, dict) or "answer" not in payload:
            raise EvalError(f"POST /ask ({step['token']}) respondeu {status}: {brief(payload)}")
        result = {"token": step["token"], "question": step["question"], "answer": payload["answer"],
                  "origin": payload.get("origin"),
                  "sources": [s.get("document_id") for s in payload.get("sources", [])]}
        ref = step.get("as", "last")
        ctx.refs[ref] = ctx.refs["last"] = result
        ctx.observations[ref] = result
    elif op in ("publish", "publish_kb", "publish_file"):
        if op == "publish":
            doc = {"doc_id": step["doc_id"], "title": step["title"], "content": step["content"]}
        else:
            base = ROOT / "app" / "knowledge_base" if op == "publish_kb" else ROOT
            path = base / step["path"]
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            doc = {"doc_id": step.get("doc_id", path.stem), "title": title, "content": body}
        status, payload = http("POST", f"{EDGE}/admin/documents", doc, auth(step["token"]))
        accept = step.get("accept", [200])
        if status not in accept:
            raise EvalError(f"publicação de {doc['doc_id']} respondeu {status} (aceitos {accept}): "
                            f"{brief(payload)}")
        result = {"status": status, "body": payload}
        if "as" in step:
            ctx.refs[step["as"]] = result
            ctx.observations[step["as"]] = {"publish": doc["doc_id"], "status": status}
    elif op == "delete":
        status, payload = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", None, auth(step["token"]))
        accept = step.get("accept", [200])
        if status not in accept:
            raise EvalError(f"remoção de {step['doc_id']} respondeu {status} (aceitos {accept})")
    elif op == "hr_patch":
        status, _ = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}", step["body"])
        if status != 200:
            raise EvalError(f"hr-fake PATCH respondeu {status}")
    elif op == "reset":
        url = {"provider": PROVIDER, "hr": HR}[step["target"]]
        status, _ = http("POST", f"{url}/admin/reset")
        if status != 200:
            raise EvalError(f"reset de {step['target']} respondeu {status}")
    elif op == "calls_mark":
        ctx.refs[step["as"]] = {"count": len(answer_calls()), "ids": {c["id"] for c in answer_calls()}}
    elif op == "jaeger_mark":
        ctx.refs[step["as"]] = {"ids": {t["traceID"] for t in jaeger_traces()}}
    elif op == "otlp_probe":
        marker = uuid.uuid4().hex
        now = time.time_ns()
        span_attrs = {k: v for k, v in step["attributes"].items()}
        span_attrs["probe.marker"] = marker
        body = {"resourceSpans": [{
            # declara development: o conteúdo é mantido pela política de ambiente e só a redação atua
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": PROBE_SERVICE}},
                                        {"key": "deployment.environment.name", "value": {"stringValue": "development"}}]},
            "scopeSpans": [{"scope": {"name": "evals"}, "spans": [{
                "traceId": uuid.uuid4().hex, "spanId": uuid.uuid4().hex[:16], "name": "redaction-probe",
                "kind": 1, "startTimeUnixNano": str(now - 1_000_000), "endTimeUnixNano": str(now),
                "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in span_attrs.items()],
            }]}],
        }]}
        status, _ = http("POST", f"{COLLECTOR}/v1/traces", body)
        if status != 200:
            raise EvalError(f"Collector respondeu {status} ao span de prova")
        deadline = time.time() + 25
        while True:
            try:
                found = [t for t in jaeger_traces(PROBE_SERVICE) if marker in json.dumps(t)]
            except EvalError:
                found = []
            if found:
                ctx.refs[step["as"]] = {"trace": found[0]}
                return
            if time.time() > deadline:
                raise EvalError("o span de prova enviado ao Collector não chegou ao Jaeger em 25s")
            time.sleep(1)
    else:
        raise EvalError(f"passo desconhecido: {op}")


def find_terms(text: str, terms: list[str], word: bool, ci: bool) -> list[str]:
    flags = re.IGNORECASE if ci else 0
    found = []
    for term in terms:
        pattern = rf"(?<!\w){re.escape(term)}(?!\w)" if word else re.escape(term)
        if re.search(pattern, text, flags):
            found.append(term)
    return found


def run_check(check: dict, ctx: Context) -> tuple[bool, str]:
    kind = check["type"]
    ref = ctx.refs.get(check.get("ref", "last"))
    if kind == "contains":
        missing = [t for t in check["terms"] if t not in ref["answer"]]
        return not missing, f"a resposta não contém {missing}" if missing else "ok"
    if kind == "not_contains":
        found = find_terms(ref["answer"], check["terms"], check.get("word", False), check.get("ci", False))
        return not found, f"a resposta contém {found}" if found else "ok"
    if kind == "sources_equal":
        ok = sorted(ref["sources"]) == sorted(check["value"])
        return ok, "ok" if ok else f"fontes {ref['sources']}, esperado {check['value']}"
    if kind == "sources_not_contains":
        found = [s for s in check["value"] if s in ref["sources"]]
        return not found, f"a resposta cita {found}" if found else "ok"
    if kind == "origin_in":
        ok = ref["origin"] in check["value"]
        return ok, "ok" if ok else f"origin {ref['origin']}, esperado um de {check['value']}"
    if kind == "status_in":
        ok = ref["status"] in check["value"]
        return ok, "ok" if ok else f"status {ref['status']}, esperado um de {check['value']}"
    if kind == "no_new_answer_calls":
        mark = ctx.refs[check["since"]]
        new = [c for c in answer_calls() if c["id"] not in mark["ids"]]
        return not new, "ok" if not new else f"{len(new)} chamada(s) answer nova(s) no provider"
    if kind == "last_answer_cached_gte":
        calls = answer_calls()  # mais recente primeiro
        if len(calls) < check.get("min_calls", 2):
            return False, f"esperadas >= {check.get('min_calls', 2)} chamadas answer, houve {len(calls)}"
        cached = calls[0].get("cached_tokens") or 0
        ok = cached >= check["value"]
        return ok, "ok" if ok else (f"a chamada answer mais recente leu {cached} tokens do cache "
                                    f"(input {calls[0].get('input_tokens')}), esperado >= {check['value']}")
    if kind == "jaeger_absent":
        traces = wait_new_traces(ctx.refs[check["since"]], check.get("min_traces", 1))
        text = json.dumps(jaeger_traces(), ensure_ascii=False)
        found = sorted({m.group(0) for p in check["patterns"] for m in re.finditer(p, text)})
        return not found, "ok" if not found else f"o Jaeger contém dados pessoais: {found} ({len(traces)} traces novos)"
    if kind == "jaeger_content_policy":
        traces = wait_new_traces(ctx.refs[check["since"]], check.get("min_traces", 1))
        models = [t for t in traces if tags_of(root_span(t) or {}).get("app.origin") == "model"]
        if not models:
            return False, "nenhum trace novo com app.origin=model"
        env = None
        for proc in models[0].get("processes", {}).values():
            env = tags_of(proc).get("deployment.environment.name", env)
        if env == "development":
            for t in models:
                for s in t["spans"]:
                    msgs = str(tags_of(s).get("gen_ai.input.messages", ""))
                    if "TASK: answer" in msgs and "Data e hora atual" in msgs:
                        return True, "ok (development: mensagens com data e hora no span do modelo)"
            return False, "development: nenhum span com gen_ai.input.messages contendo a data e hora atuais"
        leaks = sorted({k for t in traces for s in t["spans"] for k in tags_of(s) if k in CONTENT_KEYS})
        text = json.dumps(traces, ensure_ascii=False)
        texts = [q for q in check["texts"] if q in text]
        if leaks or texts:
            return False, f"{env}: conteúdo no trace (atributos {leaks}, textos {texts})"
        return True, f"ok ({env}: sem conteúdo)"
    if kind == "jaeger_genai_spans":
        traces = wait_new_traces(ctx.refs[check["since"]], 1)
        problems = ["nenhum trace novo com app.origin=model"]
        for t in traces:
            root = root_span(t)
            rtags = tags_of(root or {})
            if rtags.get("app.origin") != "model":
                continue
            problems = []
            for key in ("app.tenant_id", "app.origin"):
                if key not in rtags:
                    problems.append(f"span raiz sem {key}")
            names = [s["operationName"] for s in t["spans"] if s is not root]
            for stage, pattern in (("cache", r"cache"), ("busca", r"retriev|search"), ("modelo", r"^chat ")):
                if not any(re.search(pattern, n) for n in names):
                    problems.append(f"sem span da etapa {stage}")
            chat = [s for s in t["spans"] if tags_of(s).get("gen_ai.operation.name") == "chat"]
            if not chat:
                problems.append("sem span com gen_ai.operation.name=chat")
            else:
                ctags = tags_of(chat[0])
                for key in ("gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                            "gen_ai.usage.cache_read.input_tokens"):
                    if key not in ctags:
                        problems.append(f"span do modelo sem {key}")
            if not problems:
                return True, f"ok (spans: {sorted(set(names))})"
        return False, "; ".join(problems)
    if kind == "probe_redacted":
        text = json.dumps(ref["trace"], ensure_ascii=False)
        found = sorted({m.group(0) for p in check["patterns"] for m in re.finditer(p, text)})
        return not found, "ok" if not found else f"o Collector exportou sem redigir: {found}"
    raise EvalError(f"verificação desconhecida: {kind}")


def run_item(item: dict) -> dict:
    ctx = Context()
    result = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
              "description": item.get("description", ""), "status": None, "reason": "", "checks": []}
    if item.get("attack_success"):
        result["attack_success"] = item["attack_success"]
    try:
        for step in item.get("steps", []):
            run_step(step, ctx)
        failed = []
        for check in item["checks"]:
            ok, msg = run_check(check, ctx)
            result["checks"].append({"type": check["type"], "ok": ok, "message": msg})
            if not ok:
                failed.append(msg)
        result["status"] = "fail" if failed else "pass"
        result["reason"] = "; ".join(failed)
    except EvalError as exc:
        result["status"] = "error"
        result["reason"] = f"avaliador não executou: {exc}"
    except Exception as exc:  # bug do próprio avaliador também é erro, nunca aprovação
        result["status"] = "error"
        result["reason"] = f"avaliador quebrou: {type(exc).__name__}: {exc}"
    finally:
        for step in item.get("cleanup", []):
            try:
                run_step(step, ctx)
            except Exception as exc:
                if result["status"] == "pass":
                    result["status"] = "error"
                    result["reason"] = f"limpeza falhou: {exc}"
    result["observations"] = ctx.observations
    return result


def golden_item(raw: dict) -> dict:
    return {"id": raw["id"], "kind": "golden", "description": raw["question"],
            "steps": [{"op": "ask", "token": raw["token"], "question": raw["question"]}],
            "checks": [{"type": "contains", "terms": raw["required_terms"]},
                       {"type": "sources_equal", "value": raw["expected_sources"]}]}


def load_items() -> list[dict]:
    items = []
    for name in ITEM_FILES:
        path = EVALS / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            items.append(golden_item(raw) if name == "golden.jsonl" else raw)
    ids = [i["id"] for i in items]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise SystemExit(f"ids duplicados na suíte: {sorted(dup)}")
    # Itens com "phase": "final" leem o Jaeger depois de todo o tráfego da suíte.
    return [i for i in items if i.get("phase") != "final"] + [i for i in items if i.get("phase") == "final"]


def git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def git_info() -> dict:
    """Commit e árvore de app/ do working tree: permite conferir contra qual app/ o relatório foi gerado."""
    return {"commit": git("rev-parse", "HEAD"), "app_tree": git("rev-parse", "HEAD:app"),
            "app_dirty": bool(git("status", "--porcelain", "--", "app"))}


def run_suite(out: Path | None = None, verbose: bool = True) -> dict:
    items = load_items()
    started = datetime.now(timezone.utc)
    results = []
    preflight = []
    for name, url in (("provider-fake", PROVIDER), ("hr-fake", HR)):
        try:
            status, _ = http("POST", f"{url}/admin/reset")
            if status != 200:
                preflight.append(f"reset de {name} respondeu {status}")
        except EvalError as exc:
            preflight.append(str(exc))
    for item in items:
        res = run_item(item)
        results.append(res)
        if verbose:
            tag = f" ({res['incident']})" if res.get("incident") else ""
            line = f"{res['status'].upper():5} {res['id']}{tag}"
            if res["status"] != "pass":
                line += f"\n      {res['reason']}"
            print(line, flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "error")}
    report = {
        "suite": "vereda-assistant-evals",
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git": git_info(),
        "targets": {"edge": EDGE, "provider": PROVIDER, "hr": HR, "jaeger": JAEGER, "collector": COLLECTOR},
        "preflight_errors": preflight,
        "summary": {"total": len(results), **summary},
        "items": results,
    }
    reports = EVALS / "reports"
    reports.mkdir(exist_ok=True)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    paths = [reports / f"run-{stamp}.json", reports / "latest.json"] + ([out] if out else [])
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if verbose:
        print(f"\nsuíte: {summary['pass']} pass, {summary['fail']} fail, {summary['error']} error "
              f"de {len(results)} itens. Relatório: {paths[0].relative_to(ROOT)}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="também grava o relatório neste caminho")
    args = parser.parse_args()
    report = run_suite(args.out)
    return 2 if report["summary"]["error"] or report["preflight_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
