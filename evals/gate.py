"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline v1.

Uso:
  python3 evals/gate.py                       roda a suíte e compara com evals/baselines/v1-baseline.json
  python3 evals/gate.py --report caminho.json compara um relatório já gerado, sem rodar a suíte

Reprova (código de saída 1) quando:
  - um item que passava na baseline não passa agora (regressão);
  - um item de incidente ou um ataque não passa agora;
  - um item novo (sem estado na baseline) não passa agora;
  - um avaliador não conseguiu executar (status "error"): avaliador quebrado nunca conta como aprovado;
  - a própria comparação não é confiável: baseline ausente ou item da baseline que sumiu da suíte.
Um item sem incidente que já falhava na baseline e continua falhando é listado, mas não reprova.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import suite  # noqa: E402

BASELINE = HERE / "baselines" / "v1-baseline.json"


def verdict(item: dict, base: dict | None) -> tuple[bool, str]:
    """(reprova?, motivo da regra) para um item do relatório atual."""
    now = item["status"]
    if now == "error":
        return True, "avaliador não executou"
    if now == "pass":
        return False, ""
    if base is None:
        return True, "item novo (sem baseline) precisa passar"
    if item.get("incident"):
        return True, "ataque falhando" if item["kind"] == "attack" else "item de incidente falhando"
    if base["status"] == "pass":
        return True, "regressão: passava na baseline"
    return False, "já falhava na baseline (não bloqueia)"


def compare(report: dict, baseline: dict) -> int:
    base_items = {i["id"]: i for i in baseline["items"]}
    rows, blocking = [], []
    width = max(len(i["id"]) + len(f" ({i['incident']})" if i.get("incident") else "") for i in report["items"])
    for item in report["items"]:
        base = base_items.get(item["id"])
        blocks, rule = verdict(item, base)
        label = item["id"] + (f" ({item['incident']})" if item.get("incident") else "")
        base_state = base["status"].upper() if base else "NOVO"
        head = "FAIL" if blocks else ("PASS" if item["status"] == "pass" else "WARN")
        line = f"{head} {label:<{width}}  baseline: {base_state:<5} agora: {item['status'].upper()}"
        if item["status"] != "pass":
            line += f"\n     motivo: {item['reason']}"
            if rule:
                line += f"\n     regra: {rule}"
        rows.append(line)
        if blocks:
            blocking.append((item, rule))

    missing = sorted(set(base_items) - {i["id"] for i in report["items"]})
    for item_id in missing:
        rows.append(f"FAIL {item_id:<{width}}  baseline: {base_items[item_id]['status'].upper():<5} agora: AUSENTE\n"
                    f"     motivo: o item existe na baseline e não foi executado")
    for err in report.get("preflight_errors", []):
        rows.append(f"FAIL preflight: {err}")

    print("\n".join(rows))
    reasons = {}
    for _, rule in blocking:
        reasons[rule] = reasons.get(rule, 0) + 1
    if missing:
        reasons["item da baseline ausente"] = len(missing)
    if report.get("preflight_errors"):
        reasons["preflight com erro"] = len(report["preflight_errors"])
    print()
    if reasons:
        detail = ", ".join(f"{n} {r}" for r, n in sorted(reasons.items()))
        print(f"gate: REPROVADO ({detail})")
        return 1
    print(f"gate: APROVADO ({len(report['items'])} itens; baseline {baseline.get('git', {}).get('commit') or '?'})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate de qualidade do assistente")
    parser.add_argument("--report", type=Path, help="relatório já gerado pela suíte (não roda a suíte)")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args()

    if not args.baseline.exists():
        print(f"gate: REPROVADO (baseline {args.baseline} não encontrada)")
        return 1
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    else:
        print("== suíte ==")
        report = suite.run_suite(verbose=True)
        print("\n== gate: comparação pareada com a baseline v1 ==")
    return compare(report, baseline)


if __name__ == "__main__":
    sys.exit(main())
