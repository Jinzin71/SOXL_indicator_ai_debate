"""Command line entry point. Phase 1 commands only: data validation and indicator reports.

There is no order execution anywhere in this project.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from soxl_alert.config import PROJECT_ROOT, load_config
from soxl_alert.data.loader import DataSchemaError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="soxl-alert")
    parser.add_argument("--config", default=None, help="config YAML (default config/default.yaml)")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "reports"), help="report directory")
    sub = parser.add_subparsers(dest="command", required=True)
    dq = sub.add_parser(
        "data-report", help="validate data sources and write the data-quality report"
    )
    dq.add_argument(
        "--as-of", default=None, help="yyyy-mm-dd for the staleness check (default: today UTC)"
    )
    sub.add_parser("indicator-report", help="compute indicators and write the comparison report")
    bd = sub.add_parser(
        "build-dataset", help="Phase 2: features (all dates) + development labels + report"
    )
    bd.add_argument("--tests", default=None, help="test summary line to embed in the report")
    sub.add_parser("baselines", help="Phase 3: baseline models, yearly walk-forward report")
    ag = sub.add_parser("agents", help="Phase 4 debate bookkeeping (sub-agents run outside)")
    ag.add_argument(
        "action", choices=["start", "prompts", "record", "shortlist", "adjudicate", "audit"]
    )
    ag.add_argument("--debate", default=None)
    ag.add_argument("--round", type=int, default=None)
    ag.add_argument("--role", default=None)
    ag.add_argument("--raw", default=None, help="file holding the agent's verbatim reply")
    ag.add_argument("--transcripts", default=None, help="directory of sub-agent transcripts")
    ag.add_argument(
        "--call", default="{}", help="JSON: agent_type, model, started, finished, usage"
    )
    p5 = sub.add_parser("phase5", help="Phase 5: nested Optuna search and robustness controls")
    p5.add_argument("--run", default=None, help="existing run id to resume")
    p5.add_argument("--stages", default="search,agents,controls,summary,report")
    p5.add_argument("--targets", default=None, help="comma-separated target ids (search stage)")
    p6 = sub.add_parser("phase6", help="Phase 6-2..6-4: alert-rate study (development only)")
    p6.add_argument("--no-invariance", action="store_true", help="skip the OOS-perturbation re-run")
    p6.add_argument("--report", default=None, help="only (re)write the report of this run id")
    sub.add_parser("phase6-freeze", help="Phase 6-5: fix the final model (development only)")
    al = sub.add_parser("alert", help="Phase 6-7: alert for one as-of session")
    al.add_argument("--as-of", required=True, help="YYYY-MM-DD (NYSE session)")
    al.add_argument(
        "--input", default=None, help="optional SOXL OHLCV CSV (date,open,high,low,close,volume)"
    )
    al.add_argument("--card", default=None, help="registry card.json (default: latest)")
    al.add_argument("--alerts-dir", default=str(PROJECT_ROOT / "output" / "alerts"))
    rg = sub.add_parser("oos-register", help="register the final-OOS protocol (does not open OOS)")
    rg.add_argument("--card", required=True)
    ev = sub.add_parser("oos-evaluate", help="the ONE final OOS evaluation (needs user approval)")
    ev.add_argument("--approval", required=True, help="approval phrase from the registration")
    sy = sub.add_parser(
        "sync-store", help="copy the SOXL_Alert data store from a local checkout into data/raw"
    )
    sy.add_argument("--from", dest="source", required=True, help="path to a SOXL_Alert checkout")
    sy.add_argument("--symbols", nargs="*", default=None, help="market symbols (default: all)")
    sy.add_argument(
        "--role",
        choices=["oos", "dev", "eval"],
        default="oos",
        help="oos (default): the final-OOS store; dev: the frozen development store; "
        "eval: a follow-up study's evaluation store (needs --study, approval H, registration)",
    )
    sy.add_argument("--study", default=None, help="study id for --role eval")
    sy.add_argument(
        "--allow-dev-resync",
        action="store_true",
        help="required to overwrite the frozen development store (changes the model fingerprint)",
    )
    sub.add_parser("oos-report", help="final-OOS report from committed records (no re-run)")
    br = sub.add_parser("brief", help="daily T7 briefing (decision record 23)")
    mode = br.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="print message and JSON, no send")
    mode.add_argument("--send", action="store_true", help="send to Telegram")
    br.add_argument(
        "--retry", action="store_true", help="second run: end silently if already briefed"
    )
    br.add_argument(
        "--no-telegram",
        action="store_true",
        help="with --send: write log, JSON and signal file, but send no message",
    )
    br.add_argument("--no-fetch", action="store_true", help="use data/live as it is")
    br.add_argument("--no-llm", action="store_true", help="numbers only, no Gemini call")
    br.add_argument("--log", default=None, help="live log path (default live/log.jsonl)")
    br.add_argument("--out", dest="brief_out", default=None, help="directory for the JSON")
    br.add_argument(
        "--signals", default=None, help="bear/rebound signal file (decision record 38; send only)"
    )
    br.add_argument("--now", default=None, help="UTC time (ISO) to use instead of the clock")
    lr = sub.add_parser("live-report", help="cumulative live-log scores")
    lr.add_argument("--log", default=None)
    nf = sub.add_parser("live-notify-failure", help="short Telegram failure notice (no secrets)")
    nf.add_argument("--hint", default="")
    ia = sub.add_parser(
        "oos-issue-approval", help="HUMAN STEP: issue the one-time approval phrase (shown once)"
    )
    ia.add_argument("--confirm", required=True, help="the active registration id")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    out = Path(args.out)
    try:
        if args.command == "data-report":
            from soxl_alert.reports import data_quality

            as_of = (
                dt.date.fromisoformat(args.as_of) if args.as_of else dt.datetime.now(dt.UTC).date()
            )
            doc = data_quality.build(cfg, as_of)
            md, js = data_quality.write(doc, out)
            print(f"wrote {md} and {js}")
            ok = data_quality.summary_ok(doc)
            print("primary series:", "usable (no ERROR)" if ok else "NOT usable (ERROR present)")
            return 0 if ok else 2
        if args.command == "build-dataset":
            from soxl_alert.features.dataset import build_dataset, write_outputs
            from soxl_alert.reports import phase2_report

            ds = build_dataset(cfg)
            hashes = write_outputs(ds, PROJECT_ROOT / "data" / "processed")
            doc = phase2_report.build(ds, hashes, args.tests)
            for path in phase2_report.write(doc, ds, out, PROJECT_ROOT / "docs"):
                print(f"wrote {path}")
            bad = doc["features"]["availability_violations"]
            rows = doc["periods"]["development_rows"]
            print(f"development rows {rows}, availability violations {bad}")
            return 0 if bad == 0 else 2
        if args.command == "baselines":
            from soxl_alert.features.dataset import build_dataset, frame_sha256
            from soxl_alert.reports import phase3_report
            from soxl_alert.validation.evaluate import run as run_baselines

            ds = build_dataset(cfg)
            results = run_baselines(ds, cfg["baselines"])
            meta = {
                **cfg["baselines"],
                "final_oos_start": str(ds.periods.final_oos_start),
                "config": {k: cfg[k] for k in ("baselines", "research", "indicators", "labels")},
                "data_sha256": {
                    "features": frame_sha256(ds.features),
                    "labels_dev": frame_sha256(ds.labels.loc[ds.dev_mask]),
                },
            }
            for path in phase3_report.write(results, meta, PROJECT_ROOT, out):
                print(f"wrote {path}")
            return 0
        if args.command == "agents":
            from soxl_alert.agents import commands as A

            if args.action == "start":
                print(A.start(PROJECT_ROOT, cfg, args.debate))
            elif args.action == "prompts":
                for path in A.prompts(PROJECT_ROOT, args.debate, args.round):
                    print(path)
            elif args.action == "record":
                errs = A.record(
                    PROJECT_ROOT,
                    args.debate,
                    args.round,
                    args.role,
                    Path(args.raw),
                    json.loads(args.call),
                )
                print("valid" if not errs else "INVALID:\n" + "\n".join(errs))
                return 0 if not errs else 3
            elif args.action == "shortlist":
                sl = A.shortlist(PROJECT_ROOT, args.debate)
                print(f"{len(sl['candidates'])} candidates, {len(sl['rejected'])} rejected")
            elif args.action == "audit":
                from soxl_alert.agents import access_audit
                from soxl_alert.agents.debate import Debate

                path = access_audit.write(
                    Debate(PROJECT_ROOT, args.debate).dir, Path(args.transcripts)
                )
                doc = json.loads(path.read_text(encoding="utf-8"))
                print(f"{path}: {doc['n_calls_outside_own_prompt']} calls outside own prompt")
            elif args.action == "adjudicate":
                out = A.adjudicate(PROJECT_ROOT, cfg, args.debate)
                print(f"{out['n_passed']} of {out['n_candidates']} candidates passed")
                from soxl_alert.agents.debate import Debate
                from soxl_alert.reports import phase4_report

                print(phase4_report.write(Debate(PROJECT_ROOT, args.debate).dir, Path(args.out)))
            return 0
        if args.command == "phase5":
            from soxl_alert.features.dataset import build_dataset
            from soxl_alert.optimize.run import Phase5

            ph = Phase5(PROJECT_ROOT, cfg, build_dataset(cfg), run_id=args.run)
            print(f"run {ph.run_id} -> {ph.dir}", flush=True)
            only = args.targets.split(",") if args.targets else None
            stages = args.stages.split(",")
            ph.run([s for s in stages if s != "report"], only, log=lambda m: print(m, flush=True))
            if "report" in stages:
                from soxl_alert.reports import phase5_report

                print(phase5_report.write(ph.dir, out))
                print(phase5_report.log_experiment(ph.dir, PROJECT_ROOT))
            return 0
        if args.command == "phase6":
            from soxl_alert.reports import phase6_report

            if args.report:
                run_dir = PROJECT_ROOT / "experiments" / "phase6" / args.report
            else:
                from soxl_alert.alerting.run6 import run as run6
                from soxl_alert.features.dataset import build_dataset

                run_dir = run6(
                    PROJECT_ROOT,
                    cfg,
                    build_dataset(cfg),
                    invariance=not args.no_invariance,
                    log=lambda m: print(m, flush=True),
                )
            print(phase6_report.write(run_dir, out))
            return 0
        if args.command == "phase6-freeze":
            from soxl_alert.alerting.freeze import freeze
            from soxl_alert.features.dataset import build_dataset
            from soxl_alert.optimize.run import git_state

            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            out_dir = PROJECT_ROOT / "experiments" / "phase6" / f"F6-{stamp}"
            out_dir.mkdir(parents=True)
            (out_dir / "meta.json").write_text(
                json.dumps({"git_commit": git_state(PROJECT_ROOT), "created_utc": stamp}) + "\n"
            )
            freeze(PROJECT_ROOT, cfg, build_dataset(cfg), out_dir)
            return 0
        if args.command == "alert":
            import datetime as _dt

            from soxl_alert.alerting.engine import run_alert, to_markdown
            from soxl_alert.features.dataset import build_dataset

            as_of = _dt.date.fromisoformat(args.as_of)
            a = run_alert(
                PROJECT_ROOT,
                cfg,
                build_dataset(cfg),
                as_of,
                Path(args.card) if args.card else None,
                Path(args.input) if args.input else None,
            )
            d = Path(args.alerts_dir)
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{as_of}.json").write_text(
                json.dumps(a, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            (d / f"{as_of}.md").write_text(to_markdown(a), encoding="utf-8")
            print(to_markdown(a))
            return 0
        if args.command == "oos-register":
            from soxl_alert.final.oos import register
            from soxl_alert.optimize.run import git_state

            print(
                register(
                    PROJECT_ROOT,
                    cfg,
                    Path(args.card).resolve(),
                    git_state(PROJECT_ROOT),
                )
            )
            return 0
        if args.command == "oos-evaluate":
            from soxl_alert.final.oos import evaluate

            # no dataset is built here: the evaluator loads the sealed rows only after its
            # preflight, hash, approval and committed-lock steps
            print(evaluate(PROJECT_ROOT, cfg, args.approval))
            return 0
        if args.command == "oos-report":
            from soxl_alert.reports import oos_report

            print(oos_report.write(PROJECT_ROOT, out))
            return 0
        if args.command == "oos-issue-approval":
            from soxl_alert.final.oos import issue_approval

            reg = json.loads((PROJECT_ROOT / "experiments/oos/registration.json").read_text())
            if args.confirm != reg["registration_id"]:
                print("refused: --confirm must equal the active registration id")
                return 2
            print(issue_approval(PROJECT_ROOT, cfg))
            return 0
        if args.command == "brief":
            import json as _json

            from soxl_alert.live import brief as LB

            now = (
                dt.datetime.fromisoformat(args.now).astimezone(dt.UTC)
                if args.now
                else dt.datetime.now(dt.UTC)
            )
            try:
                res = LB.run(
                    PROJECT_ROOT,
                    cfg,
                    now,
                    send=args.send,
                    deliver=not args.no_telegram,
                    retry=args.retry,
                    fetch=not args.no_fetch,
                    use_llm=not args.no_llm,
                    log_path=Path(args.log) if args.log else None,
                    out_dir=Path(args.brief_out) if args.brief_out else None,
                    signals_path=Path(args.signals) if args.signals else None,
                )
            except Exception as e:
                LB.print_failure_hint(e)  # Actions ::error:: line (decision record 27)
                raise
            if res["status"] == "BRIEFED":
                print(res["message"])
                print()
                print(res["commentary_summary"])
                print(res["tickers_line"])
                print(f"JSON: {res['json']}")
                if res.get("signal_file"):
                    print(f"신호 파일: {res['signal_file']}")
            elif res["status"].startswith("FOLLOWUP"):  # decision record 36
                if res.get("message"):
                    print(res["message"])
                    print()
                print(res.get("summary") or res.get("reason") or "")
                print(_json.dumps({"status": res["status"], "date": res["date"]}))
            else:
                print(_json.dumps(res, ensure_ascii=False))
            return 0
        if args.command == "live-report":
            import json as _json

            from soxl_alert.live import livelog

            log = Path(args.log) if args.log else PROJECT_ROOT / livelog.REL
            print(_json.dumps(livelog.report(log), ensure_ascii=False, indent=1))
            return 0
        if args.command == "live-notify-failure":
            from soxl_alert.live import brief as LB

            LB.notify_failure(args.hint)
            print("failure notice sent")
            return 0
        if args.command == "sync-store":
            from soxl_alert.data.store import sync_eval_store, sync_store

            if args.role == "eval":
                if not args.study:
                    print("refused: --role eval needs --study")
                    return 2
                m = sync_eval_store(
                    Path(args.source), PROJECT_ROOT, args.study, market=args.symbols
                )
                print(f"collected {len(m['files'])} files -> {m['store_dir']}")
                return 0

            if args.role == "dev" and not args.allow_dev_resync:
                print(
                    "refused: the development store is frozen (model trained on it); "
                    "use --allow-dev-resync only with the user's explicit decision"
                )
                return 2
            from soxl_alert.data.store import OOSStoreFrozen

            try:
                m = sync_store(Path(args.source), PROJECT_ROOT, market=args.symbols, role=args.role)
            except OOSStoreFrozen as exc:
                print(f"refused: {exc}")
                return 2
            print(f"synced {len(m['files'])} files from {m['source_commit']} -> {m['store_dir']}")
            return 0
        if args.command == "indicator-report":
            from soxl_alert.reports import indicator_report

            md, js = indicator_report.write(indicator_report.build(cfg), out)
            print(f"wrote {md} and {js}")
            return 0
    except DataSchemaError as exc:
        print(f"data error: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
