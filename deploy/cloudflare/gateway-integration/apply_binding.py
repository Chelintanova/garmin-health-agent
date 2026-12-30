"""Prepare gateway binding integration locally; never deploy.

Run explicitly against a verified copy of D:/GarminMCP-Test. Backs up two
files and refuses changed anchors or an existing binding/helper.
"""

import argparse
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gateway", type=Path)
    args = parser.parse_args()
    root = args.gateway.resolve(strict=True)
    report = root / "src/mcp/report.ts"
    config = root / "wrangler.json"
    helper = root / "src/mcp/report_binding.ts"
    report_backup = report.with_suffix(".ts.before-python-binding")
    config_backup = config.with_suffix(".json.before-python-binding")
    for p in (helper, report_backup, config_backup):
        if p.exists():
            raise SystemExit("Existing backup or integration; stop.")
    source = report.read_text(encoding="utf-8-sig")
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    assert settings["name"] == "garmin-mcp-test", "Wrong Worker"
    assert not any(
        s.get("binding") == "PYTHON_REPORT"
        for s in settings.get("services", [])
    )
    old_import = (
        "import { batterySamples, measuredBatteryFields, "
        'BATTERY_FIELDS } from "./bodyBattery";'
    )
    old_return = (
        "return {asOf:new Date().toISOString(),failed,"
        "optionalFailed:[...new Set(optionalFailed)],rows};"
    )
    assert source.count(old_import) == 1 and source.count(old_return) == 1, (
        "Source drift; stop"
    )
    source = source.replace(
        old_import,
        old_import
        + (
            "\nimport {throughPrivatePython, type Binding} "
            'from "./report_binding";'
        ),
    )
    replacement = """
  const status=(name:string, value:unknown) => {
    const errors=name==="bodyBattery"?optionalFailed:failed;
    return {status:errors.some(e=>e.startsWith(name))?"error":
      value===null?"empty":"ok",value};
  };
  const sources={
    daily:status("daily",daily),sleep:status("sleep",sleep),
    hrv:status("HRV",hrvRows),bodyBattery:status("bodyBattery",batteryData),
    activities:status("activities",activities)
  };
  // No Garmin API retry; fallback uses the same snapshot.
  const ts={asOf:new Date(measuredAsOf).toISOString(),failed,
    optionalFailed:[...new Set(optionalFailed)],rows};
  return throughPrivatePython(
    (env as Env & {PYTHON_REPORT?:Binding}).PYTHON_REPORT,sources,ts);
""".strip()
    source = source.replace(old_return, replacement)
    settings.setdefault("services", []).append(
        {"binding": "PYTHON_REPORT", "service": "garmin-health-python-private"}
    )
    shutil.copyfile(report, report_backup)
    shutil.copyfile(config, config_backup)
    shutil.copyfile(HERE / "report_binding.ts", helper)
    report.write_text(source, encoding="utf-8")
    config.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    print("Local integration prepared, backups kept. No deployment.")


if __name__ == "__main__":
    main()
