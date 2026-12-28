"""Read-only QBO Reports API adapter into canonical monthly KPI snapshots."""
from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HEADERS = ("entity", "period", "currency", "basis", "metric", "value", "source_ref")
PL = ("revenue", "cogs", "opex", "other_income", "other_expense", "net_income")
BS = ("cash", "ar", "ap", "current_assets", "current_liabilities", "total_assets", "total_liabilities", "total_equity")
REPORT_METRICS = {"ProfitAndLoss": PL, "BalanceSheet": BS}
METRICS = PL + BS
HOSTS = {"sandbox": "https://sandbox-quickbooks.api.intuit.com", "production": "https://quickbooks.api.intuit.com"}
# Strict subset shared by the local model; no FX or currencies requiring
# other minor units.
CURRENCIES = {"USD", "CAD", "EUR", "GBP", "AUD", "NZD", "CHF", "SGD", "HKD", "CNY", "INR", "MXN", "BRL", "ZAR", "PLN", "NOK", "SEK", "DKK", "AED", "SAR", "ILS", "TRY", "CZK", "HUF", "RON", "THB", "MYR", "PHP", "IDR"}
OPTIONAL_SECTION_ZERO = {"cogs", "opex", "other_income", "other_expense", "cash", "ar", "ap"}
CONFIG_LIMIT = 2 * 1024 * 1024
RESPONSE_LIMIT = 8 * 1024 * 1024
MAX_MONTHS = 24
MAX_ENTITIES = 6
MAX_REPORT_ROWS = 80_000
TRANSIENT_HTTP = {429, 500, 502, 503, 504}
IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ENV_NAME = re.compile(r"^QBO_[A-Z0-9_]{1,64}$")
AMOUNT = re.compile(r"^-?(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,2})?$")


class SyncError(ValueError):
    """Safe, redacted diagnostic. Never attach provider response text."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SyncError("duplicate JSON property; input rejected")
        result[key] = value
    return result


def load_json_bytes(payload):
    try:
        return json.loads(payload, object_pairs_hook=object_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(SyncError("non-finite JSON rejected")))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SyncError("invalid JSON") from None


def validate_month(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", raw):
        raise SyncError("period must be YYYY-MM")
    year, month = map(int, raw.split("-"))
    if not 1900 <= year <= 9998:
        raise SyncError("period year outside supported range")
    return year, month


def month_window(period):
    y, m = validate_month(period)
    return date(y, m, 1).isoformat(), date(y, m, calendar.monthrange(y, m)[1]).isoformat()


def periods(start, end):
    y, m = validate_month(start)
    end_y, end_m = validate_month(end)
    begin = y * 12 + m - 1
    finish = end_y * 12 + end_m - 1
    if finish < begin or finish - begin + 1 > MAX_MONTHS:
        raise SyncError("month range invalid or exceeds bounded sync limit")
    return [f"{index // 12:04d}-{index % 12 + 1:02d}" for index in range(begin, finish + 1)]


def validate_text(value, label, maximum=200, allow_empty=False):
    if (not isinstance(value, str) or len(value) > maximum or (not allow_empty and not value)
            or value.strip() != value or any(ord(c) < 32 for c in value)):
        raise SyncError(f"invalid {label}")
    return value


def validate_selector(selector, metric):
    required = {"path", "row", "label", "when_absent", "absence_reason"}
    if not isinstance(selector, dict) or set(selector) != required:
        raise SyncError("invalid metric selector fields")
    path = selector["path"]
    if not isinstance(path, list) or not path or len(path) > 12:
        raise SyncError("metric selector requires a nonempty section path")
    for part in path:
        validate_text(part, "section path token")
        if not (part.startswith("group:") or part.startswith("header:")) or not part.split(":", 1)[1]:
            raise SyncError("section paths require group: or header: tokens")
    if selector["row"] not in ("summary", "data"):
        raise SyncError("metric row kind must be summary or data")
    validate_text(selector["label"], "row label")
    if selector["when_absent"] not in ("error", "zero_if_section_absent"):
        raise SyncError("invalid absent-category policy")
    if selector["when_absent"] == "zero_if_section_absent":
        if (metric not in OPTIONAL_SECTION_ZERO or selector["row"] != "summary"
                or not path[-1].startswith("group:")):
            raise SyncError("absent-zero only supported for reviewed optional whole-group totals")
        validate_text(selector["absence_reason"], "absence justification", 500)
    elif selector["absence_reason"] is not None:
        raise SyncError("absence_reason must be null for required categories")


def validate_profile(profile):
    if not isinstance(profile, dict) or set(profile) != {"accounting_standard", "reports"}:
        raise SyncError("invalid mapping profile")
    validate_text(profile["accounting_standard"], "accounting standard")
    if not isinstance(profile["reports"], dict) or set(profile["reports"]) != set(REPORT_METRICS):
        raise SyncError("profile must configure exactly both supported report types")
    for report, metrics in REPORT_METRICS.items():
        config = profile["reports"][report]
        if not isinstance(config, dict) or set(config) != {"column_titles", "allowed_top_groups", "metrics"}:
            raise SyncError("invalid report mapping fields")
        titles = config["column_titles"]
        if not isinstance(titles, list) or len(titles) != 2:
            raise SyncError("mapping must specify exactly two column titles")
        validate_text(titles[0], "account column title", allow_empty=True)
        # Full-value column only; reject scaled/currency-embedded titles.
        if titles[1] not in ("Total", "Amount", "Balance", ""):
            raise SyncError("unsupported money-column title or units")
        groups = config["allowed_top_groups"]
        if not isinstance(groups, list) or not groups or len(set(groups)) != len(groups):
            raise SyncError("allowed top-level groups must be unique and nonempty")
        for group in groups:
            validate_text(group, "top-level group")
            if not group.startswith("group:"):
                raise SyncError("top-level allowlist requires group: tokens")
        selectors = config["metrics"]
        if not isinstance(selectors, dict) or set(selectors) != set(metrics):
            raise SyncError("mapping must include each expected report metric exactly once")
        identities = set()
        for metric, selector in selectors.items():
            validate_selector(selector, metric)
            key = (tuple(selector["path"]), selector["row"], selector["label"])
            if key in identities or selector["path"][0] not in groups:
                raise SyncError("duplicate metric source or path outside allowed report scope")
            identities.add(key)


def validate_config(config):
    if (not isinstance(config, dict) or set(config) != {"schema_version", "environment", "minorversion", "entities", "profiles"}
            or type(config["schema_version"]) is not int or config["schema_version"] != 1):
        raise SyncError("unsupported sync configuration")
    if config["environment"] not in HOSTS:
        raise SyncError("environment must be sandbox or production")
    if type(config["minorversion"]) is not int or not 75 <= config["minorversion"] <= 999:
        raise SyncError("minorversion must be explicitly reviewed and at least 75")
    profiles = config["profiles"]
    if not isinstance(profiles, dict) or not profiles:
        raise SyncError("configuration needs explicit mapping profiles")
    for name, profile in profiles.items():
        if not isinstance(name, str) or not IDENT.fullmatch(name):
            raise SyncError("invalid mapping profile identifier")
        validate_profile(profile)
    entities = config["entities"]
    if not isinstance(entities, list) or not 1 <= len(entities) <= MAX_ENTITIES:
        raise SyncError("configuration requires bounded explicit entities")
    aliases, realm_envs, token_envs = set(), set(), set()
    for entity in entities:
        if not isinstance(entity, dict) or set(entity) != {"entity", "currency", "realm_id_env", "access_token_env", "profile"}:
            raise SyncError("invalid entity configuration")
        alias = entity["entity"]
        if not isinstance(alias, str) or not IDENT.fullmatch(alias) or alias.casefold() in aliases:
            raise SyncError("invalid or duplicate local entity alias")
        aliases.add(alias.casefold())
        if entity["currency"] not in CURRENCIES:
            raise SyncError("unsupported currency; only documented two-decimal currencies")
        if entity["profile"] not in profiles:
            raise SyncError("unknown entity mapping profile")
        for field, seen in (("realm_id_env", realm_envs), ("access_token_env", token_envs)):
            name = entity[field]
            if not isinstance(name, str) or not ENV_NAME.fullmatch(name) or name in seen:
                raise SyncError("credential environment variables must be explicit and unique")
            seen.add(name)
    if realm_envs & token_envs:
        raise SyncError("realm and token environment variable names must differ")
    return config


def read_config(path):
    with Path(path).open("rb") as handle:
        payload = handle.read(CONFIG_LIMIT + 1)
    if len(payload) > CONFIG_LIMIT:
        raise SyncError("configuration exceeds local size limit")
    return validate_config(load_json_bytes(payload))


def credentials(config, environ=None):
    env = os.environ if environ is None else environ
    resolved = []
    realm_ids = set()
    for entity in config["entities"]:
        realm = env.get(entity["realm_id_env"])
        token = env.get(entity["access_token_env"])
        if not isinstance(realm, str) or not re.fullmatch(r"[0-9]{1,32}", realm):
            raise SyncError("missing or invalid authorized realm ID environment value")
        if realm in realm_ids:
            raise SyncError("same company mapped under multiple entity aliases")
        realm_ids.add(realm)
        if (not isinstance(token, str) or not 1 <= len(token) <= 8192
                or re.search(r"\s|[\x00-\x1f\x7f]", token)):
            raise SyncError("missing or invalid access credential environment value")
        resolved.append((entity, realm, token))
    return resolved


def provider_timestamp(raw):
    if not isinstance(raw, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})", raw):
        raise SyncError("invalid provider report timestamp")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        fraction = re.search(r"\.(\d+)", raw)
        digits = fraction.group(1) if fraction else ""
        utc = dt.astimezone(timezone.utc).replace(microsecond=0)
        return utc.strftime("%Y-%m-%dT%H:%M:%S") + "." + digits.ljust(9, "0") + "Z"
    except (ValueError, OverflowError):
        raise SyncError("invalid provider report timestamp") from None


def amount_value(raw):
    if not isinstance(raw, str) or not AMOUNT.fullmatch(raw):
        raise SyncError("invalid amount or unexpected precision/units in report")
    try:
        value = Decimal(raw)
        if abs(value) * 100 > 9 * 10 ** 15:
            raise SyncError("report amount exceeds canonical bound")
        return Decimal(0) if value == 0 else value
    except InvalidOperation:
        raise SyncError("invalid report amount") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QBOReports:
    """Fixed-host HTTPS GET-only transport; loopback override only for local tests."""
    def __init__(self, environment, minorversion, *, _base_url=None, _sleep=time.sleep):
        if environment not in HOSTS or type(minorversion) is not int or minorversion < 75:
            raise SyncError("invalid provider endpoint configuration")
        self.base = HOSTS[environment] if _base_url is None else _base_url
        if _base_url is not None and _base_url != HOSTS[environment]:
            parsed = urlsplit(_base_url)
            if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username
                    or parsed.password or parsed.query or parsed.fragment or parsed.path
                    or parsed.port is None):
                raise SyncError("only official host or explicit loopback test transport permitted")
        self.minorversion = minorversion
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.sleep = _sleep

    def read(self, realm, token, report, period):
        if report not in REPORT_METRICS or not re.fullmatch(r"[0-9]{1,32}", realm):
            raise SyncError("unsupported report or invalid company scope")
        if not isinstance(token, str) or not token or len(token) > 8192 or re.search(r"\s|[\x00-\x1f\x7f]", token):
            raise SyncError("invalid credential")
        start, end = month_window(period)
        params = {"start_date": start, "end_date": end, "accounting_method": "Accrual",
                  "summarize_column_by": "Total", "minorversion": self.minorversion}
        url = self.base + "/v3/company/" + realm + "/reports/" + report + "?" + urlencode(params)
        req = Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"}, method="GET")
        for attempt in range(3):
            self.sleep(0.15)  # pace sequential GETs below the provider per-second ceiling
            try:
                with self.opener.open(req, timeout=20) as response:
                    payload = response.read(RESPONSE_LIMIT + 1)
                if len(payload) > RESPONSE_LIMIT:
                    raise SyncError("provider response exceeds bounded size")
                data = load_json_bytes(payload)
                if not isinstance(data, dict) or "Fault" in data:
                    raise SyncError("provider report returned an error")
                return data
            except HTTPError as exc:
                code = exc.code
                retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                exc.close()
                if code in TRANSIENT_HTTP and attempt < 2:
                    delay = 60 if code == 429 else 2 ** attempt
                    if retry_after.isdigit():
                        delay = max(delay, int(retry_after))
                    if delay > 120 or (retry_after and not retry_after.isdigit()):
                        raise SyncError("provider requested delayed retry; rerun later without partial output") from None
                    self.sleep(delay)
                    continue
                if code in (401, 403):
                    raise SyncError(f"QBO access rejected (HTTP {code}); verify authorized scope/environment or renew token") from None
                raise SyncError(f"QBO report request failed (HTTP {code}); no partial output") from None
            except (URLError, OSError, TimeoutError):
                if attempt < 2:
                    self.sleep(2 ** attempt)
                    continue
                raise SyncError("QBO report transport failed; no partial output") from None
        raise SyncError("QBO retry limit reached")


def verified_header(data, report, period, currency, profile):
    # Strict surface: no customer, vendor, class, account, location, unit or
    # unknown scope metadata is accepted. Unknown variants require review.
    if set(data) != {"Header", "Columns", "Rows"}:
        raise SyncError("unexpected report body fields")
    header = data["Header"]
    required = {"Time", "ReportName", "ReportBasis", "StartPeriod", "EndPeriod",
                "SummarizeColumnsBy", "Currency", "Option"}
    if not isinstance(header, dict) or set(header) != required:
        raise SyncError("report header missing or unexpected scope/units")
    start, end = month_window(period)
    if (header["ReportName"] != report or header["ReportBasis"] != "Accrual"
            or header["StartPeriod"] != start or header["EndPeriod"] != end
            or header["SummarizeColumnsBy"] != "Total" or header["Currency"] != currency):
        raise SyncError("provider report name/basis/period/scope/currency mismatch")
    options = header["Option"]
    if not isinstance(options, list):
        raise SyncError("missing report options")
    values = {}
    for item in options:
        if not isinstance(item, dict) or set(item) != {"Name", "Value"} or item["Name"] in values:
            raise SyncError("malformed or duplicate report options")
        values[item["Name"]] = item["Value"]
    if set(values) != {"AccountingStandard", "NoReportData"}:
        raise SyncError("unexpected report option/units or missing report completeness evidence")
    if values["AccountingStandard"] != profile["accounting_standard"] or values["NoReportData"] != "false":
        raise SyncError("accounting standard mismatch or no provider report data")
    columns = data["Columns"]
    if not isinstance(columns, dict) or set(columns) != {"Column"}:
        raise SyncError("malformed report columns")
    columns = columns["Column"]
    if not isinstance(columns, list) or len(columns) != 2:
        raise SyncError("expected exactly account and single unscaled money column")
    expected_titles = profile["reports"][report]["column_titles"]
    for idx, col in enumerate(columns):
        if (not isinstance(col, dict) or not {"ColTitle", "ColType"} <= set(col)
                or set(col) - {"ColTitle", "ColType", "MetaData"}
                or col["ColType"] != ("Account", "Money")[idx]
                or col["ColTitle"] != expected_titles[idx]):
            raise SyncError("unexpected report column type, title or units")
        if "MetaData" in col:
            meta = col["MetaData"]
            if (not isinstance(meta, list) or len(meta) != 1 or not isinstance(meta[0], dict)
                    or set(meta[0]) != {"Name", "Value"} or meta[0]["Name"] != "ColKey"
                    or meta[0]["Value"] != ("account", "total")[idx]):
                raise SyncError("unexpected report column metadata/units")
    return provider_timestamp(header["Time"])


def column_values(content, *, header=False):
    if not isinstance(content, dict) or set(content) != {"ColData"}:
        raise SyncError("malformed report row/header")
    cols = content["ColData"]
    if not isinstance(cols, list) or len(cols) != 2:
        raise SyncError("report row columns disagree with header")
    out = []
    for item in cols:
        if (not isinstance(item, dict) or "value" not in item
                or set(item) - {"value", "id", "href"} or not isinstance(item["value"], str)):
            raise SyncError("malformed report cell")
        if item.get("href"):
            raise SyncError("unexpected quick-zoom payload; only report totals accepted")
        out.append(item["value"])
    for value in out:
        if "unable to display more data" in value.casefold():
            raise SyncError("provider report is truncated; no snapshot accepted")
    label = validate_text(out[0], "report row label", 500, allow_empty=header)
    if header:
        if out[1] != "":
            raise SyncError("unexpected monetary section header")
        return label
    value = amount_value(out[1])
    return label, value


def extract_report(data, report, period, currency, profile):
    provider_time = verified_header(data, report, period, currency, profile)
    expected = profile["reports"][report]
    root_groups = set(expected["allowed_top_groups"])
    sections = {}
    amounts = {}
    row_count = 0

    def visit(container, path):
        nonlocal row_count
        if not isinstance(container, dict) or set(container) != {"Row"} or not isinstance(container["Row"], list):
            raise SyncError("malformed report row container")
        if len(path) > 12:
            raise SyncError("report nesting exceeds safe limit")
        for row in container["Row"]:
            row_count += 1
            if row_count > MAX_REPORT_ROWS:
                raise SyncError("report row count exceeds local limit")
            if not isinstance(row, dict):
                raise SyncError("malformed report row")
            if row.get("type") == "Section":
                if set(row) - {"type", "group", "Header", "Rows", "Summary"}:
                    raise SyncError("unexpected section fields")
                group = row.get("group")
                header_label = column_values(row["Header"], header=True) if "Header" in row else ""
                if group is not None:
                    token = "group:" + validate_text(group, "section group")
                elif header_label:
                    token = "header:" + header_label
                else:
                    raise SyncError("section has no stable group or header label")
                next_path = (*path, token)
                if len(next_path) == 1 and token not in root_groups:
                    raise SyncError("unexpected top-level report group")
                sections[next_path] = sections.get(next_path, 0) + 1
                if sections[next_path] != 1:
                    raise SyncError("duplicate or ambiguous report section path")
                if "Rows" in row:
                    visit(row["Rows"], next_path)
                if "Summary" in row:
                    label, value = column_values(row["Summary"])
                    key = (next_path, "summary", label)
                    if key in amounts:
                        raise SyncError("duplicate report summary")
                    amounts[key] = value
                if "Rows" not in row and "Summary" not in row:
                    raise SyncError("section has neither rows nor summary")
            elif row.get("type") == "Data":
                if not path or set(row) != {"type", "ColData"}:
                    raise SyncError("malformed data row or ungrouped scope")
                label, value = column_values({"ColData": row["ColData"]})
                key = (path, "data", label)
                if key in amounts:
                    raise SyncError("duplicate or ambiguous data row label")
                amounts[key] = value
            else:
                raise SyncError("unexpected report row type")
    visit(data["Rows"], ())
    if row_count == 0:
        raise SyncError("empty report")
    result = {}
    used = set()
    for metric, selector in expected["metrics"].items():
        path = tuple(selector["path"])
        key = (path, selector["row"], selector["label"])
        absent = False
        if key in amounts:
            value = amounts[key]
        elif selector["when_absent"] == "zero_if_section_absent":
            # This deliberately cannot rescue a renamed/missing total inside
            # an existing group, nor a group that moved elsewhere.
            if path in sections or (path[:-1] and path[:-1] not in sections) or any(
                p[-1] == path[-1] for p in sections):
                raise SyncError(f"missing expected total or moved section for {metric}")
            value, absent = Decimal(0), True
        else:
            raise SyncError(f"missing expected report metric {metric}")
        if key in used:
            raise SyncError("metric sources overlap")
        used.add(key)
        src = digest({"selector": selector, "absent_group_zero": absent})[:24]
        result[metric] = (value, f"{provider_time}|{src}|{'approved-absent-group-zero' if absent else 'reported-total' if selector['row'] == 'summary' else 'reported-data'}")
    return result


def validate_controls(values):
    if set(values) != set(METRICS):
        raise SyncError("incomplete canonical metrics")
    with localcontext() as context:
        context.prec = 40
        if (values["revenue"] - values["cogs"] - values["opex"] + values["other_income"] - values["other_expense"]
                != values["net_income"]):
            raise SyncError("reported P&L totals do not reconcile")
        if values["total_assets"] != values["total_liabilities"] + values["total_equity"]:
            raise SyncError("reported balance sheet identity does not reconcile")


def sync_rows(config, start, end, *, confirm_read=False, environ=None, transport=None):
    if not confirm_read:
        raise SyncError("explicit --confirm-read required before any authorized provider GETs")
    validate_config(config)
    months = periods(start, end)
    authorized = credentials(config, environ)
    transport = transport or QBOReports(config["environment"], config["minorversion"])
    output = []
    for entity, realm, token in sorted(authorized, key=lambda row: row[0]["entity"]):
        profile = config["profiles"][entity["profile"]]
        for month in months:
            extracted = {}
            for report, fields in REPORT_METRICS.items():
                raw = transport.read(realm, token, report, month)
                mapped = extract_report(raw, report, month, entity["currency"], profile)
                if set(mapped) != set(fields):
                    raise SyncError("report metric set mismatch")
                for metric, (value, source) in mapped.items():
                    ref = "|".join(("qbo", config["environment"], entity["entity"], month, report, source))
                    extracted[metric] = (value, ref)
            validate_controls({name: item[0] for name, item in extracted.items()})
            for metric in METRICS:
                value, ref = extracted[metric]
                output.append({"entity": entity["entity"], "period": month, "currency": entity["currency"],
                               "basis": "ACCRUAL", "metric": metric, "value": format(value, ".2f"),
                               "source_ref": ref})
    return output


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=HEADERS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def atomic_output(output, payload, *, replace=False):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink():
        raise SyncError("output symlink is not permitted")
    if output.exists():
        if not output.is_file():
            raise SyncError("output must be a file")
        if output.read_bytes() == payload:
            return "unchanged"
        if not replace:
            raise SyncError("output exists with different content; explicitly authorize replacement")
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=output.parent, prefix=".qbo-", delete=False) as handle:
            name = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(name, output)
        else:
            # Exclusive atomic creation: never overwrite a concurrently created file.
            os.link(name, output)
        return "written"
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def run_sync(config, start, end, output, *, confirm_read=False, replace=False, environ=None, transport=None):
    rows = sync_rows(config, start, end, confirm_read=confirm_read, environ=environ, transport=transport)
    result = atomic_output(output, csv_bytes(rows), replace=replace)
    return {"mode": "read_only_reports", "output_state": result, "entity_count": len(config["entities"]),
            "period_count": len(periods(start, end)), "snapshot_row_count": len(rows),
            "pnl_reconciled": True, "balance_sheet_reconciled": True,
            "remote_write_operations": 0, "credentials_persisted": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync")
    sync.add_argument("--config", required=True, type=Path)
    sync.add_argument("--start", required=True)
    sync.add_argument("--end", required=True)
    sync.add_argument("--output", required=True, type=Path)
    sync.add_argument("--confirm-read", action="store_true")
    sync.add_argument("--replace-output", action="store_true")
    args = parser.parse_args()
    try:
        if not args.confirm_read:
            raise SyncError("explicit --confirm-read required before provider reads")
        value = run_sync(read_config(args.config), args.start, args.end, args.output,
                         confirm_read=True, replace=args.replace_output)
    except SyncError as exc:
        parser.exit(2, f"Error: {exc}\n")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        parser.exit(2, "Error: invalid configuration/report or local output unavailable; no partial snapshot accepted\n")
    print(json.dumps(value, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
