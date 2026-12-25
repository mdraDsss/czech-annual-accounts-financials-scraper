"""Statutory Czech Rozvaha (Balance Sheet) and Vykaz zisku a ztraty (P&L) PDF parser."""

from __future__ import annotations

import io
import re
import unicodedata
from typing import Any

from pypdf import PdfReader


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(text).lower()).strip()


_COMMA_OR_PLAIN_NUM_RE = re.compile(
    r"(?<!\w)(?:\(\s*\d{1,3}(?:,\d{3})*(?:\.\d+)?\s*\)|[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?!\w)"
)

_SPACE_GROUPED_NUM_RE = re.compile(
    r"(?<!\w)(?:\(\s*\d{1,3}(?:[\s\u00a0]\d{3})+(?:,\d+)?\s*\)|[-+]?[1-9]\d{0,2}(?:[\s\u00a0]\d{3})+(?:,\d+)?|[-+]?\d+(?:,\d+)?)(?!\w)"
)


def _parse_number(token: str, *, comma_is_decimal: bool = False) -> int | float | None:
    raw = token.strip()
    if not raw:
        return None
    neg = False
    if raw.startswith("(") and raw.endswith(")"):
        neg = True
        raw = raw[1:-1].strip()
    raw = raw.replace("\u00a0", "").replace(" ", "")
    if comma_is_decimal:
        raw = raw.replace(",", ".")
    else:
        raw = raw.replace(",", "")
    if not raw or raw in ("-", "+"):
        return None
    try:
        val: int | float = float(raw) if "." in raw else int(raw)
        if isinstance(val, float) and val.is_integer():
            val = int(val)
        return -abs(val) if neg else val
    except ValueError:
        return None


def _extract_trailing_numbers(
    line: str,
    expected_cols: int,
    *,
    uses_comma_thousands: bool,
) -> list[int | float]:
    if uses_comma_thousands:
        tokens = _COMMA_OR_PLAIN_NUM_RE.findall(line)
        parsed = [v for tok in tokens if (v := _parse_number(tok, comma_is_decimal=False)) is not None]
    else:
        cleaned = re.sub(r"\s+0\d{1,2}[a-z]?\s+", "   ", line)
        tokens = _SPACE_GROUPED_NUM_RE.findall(cleaned)
        parsed = [v for tok in tokens if (v := _parse_number(tok, comma_is_decimal=True)) is not None]

    if len(parsed) >= expected_cols:
        return parsed[-expected_cols:]
    return parsed


def _detect_unit(full_text: str) -> tuple[str, int]:
    low = _norm(full_text)
    if re.search(r"v\s+tis(?:icich|\.)\s*kc|tis\.\s*kc|in\s+thousands\s+of\s+czk", low):
        return "thousands_czk", 1000
    if re.search(r"v\s+mil(?:ionech|\.)\s*kc|in\s+millions\s+of\s+czk", low):
        return "millions_czk", 1_000_000
    return "whole_czk", 1


def _match_balance_asset_row(
    lines: list[str],
    patterns: list[str],
    *,
    uses_comma_thousands: bool,
) -> tuple[int | float | None, int | float | None]:
    for line in lines:
        nline = _norm(line)
        if any(re.search(p, nline) for p in patterns):
            nums = _extract_trailing_numbers(line, 4, uses_comma_thousands=uses_comma_thousands)
            if len(nums) >= 4:
                return nums[-2], nums[-1]
            if len(nums) == 2:
                return nums[0], nums[1]
            if len(nums) == 3:
                return nums[-2], nums[-1]
    return None, None


def _match_two_col_row(
    lines: list[str],
    patterns: list[str],
    *,
    uses_comma_thousands: bool,
) -> tuple[int | float | None, int | float | None]:
    for line in lines:
        nline = _norm(line)
        if any(re.search(p, nline) for p in patterns):
            nums = _extract_trailing_numbers(line, 2, uses_comma_thousands=uses_comma_thousands)
            if len(nums) >= 2:
                return nums[-2], nums[-1]
            if len(nums) == 1:
                return nums[0], None
    return None, None


def _scale(val: int | float | None, mult: int) -> int | float | None:
    if val is None:
        return None
    res = val * mult
    if isinstance(res, float) and res.is_integer():
        return int(res)
    return round(res, 2) if isinstance(res, float) else res


def _safe_pct(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return round((num / den) * 100.0, 2)


def _safe_ratio(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return round(num / den, 2)


def _compute_health_score(
    equity_ratio_pct: float | None,
    current_ratio: float | None,
    operating_margin_pct: float | None,
    net_margin_pct: float | None,
    yoy_revenue_growth_pct: float | None,
) -> tuple[int | None, str | None]:
    score = 0
    max_possible = 0

    if equity_ratio_pct is not None:
        max_possible += 30
        if equity_ratio_pct >= 40:
            score += 30
        elif equity_ratio_pct >= 25:
            score += 24
        elif equity_ratio_pct >= 10:
            score += 16
        elif equity_ratio_pct > 0:
            score += 8

    if current_ratio is not None:
        max_possible += 25
        if current_ratio >= 1.5:
            score += 25
        elif current_ratio >= 1.1:
            score += 18
        elif current_ratio >= 0.8:
            score += 10
        else:
            score += 4

    margin = operating_margin_pct if operating_margin_pct is not None else net_margin_pct
    if margin is not None:
        max_possible += 25
        if margin >= 15:
            score += 25
        elif margin >= 7:
            score += 20
        elif margin >= 2:
            score += 14
        elif margin >= 0:
            score += 8
        else:
            score += 2

    if yoy_revenue_growth_pct is not None:
        max_possible += 20
        if yoy_revenue_growth_pct >= 15:
            score += 20
        elif yoy_revenue_growth_pct >= 5:
            score += 16
        elif yoy_revenue_growth_pct >= 0:
            score += 11
        elif yoy_revenue_growth_pct >= -10:
            score += 6
        else:
            score += 2

    if max_possible == 0:
        return None, None

    normalized = max(0, min(100, int(round((score / max_possible) * 100))))
    if normalized >= 80:
        grade = "A"
    elif normalized >= 65:
        grade = "B"
    elif normalized >= 45:
        grade = "C"
    else:
        grade = "D"
    return normalized, grade


def parse_czech_financial_pdf(pdf_bytes: bytes, convert_units_to_czk: bool = True) -> dict[str, Any]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    total_pages = len(reader.pages)

    relevant_lines: list[str] = []
    unit_sample_parts: list[str] = []
    text_chars_total = 0

    keywords = (
        "aktiva celkem",
        "pasiva celkem",
        "vlastni kapital",
        "cizi zdroje",
        "trzby z prodeje",
        "cisty obrat",
        "provozni vysledek hospodareni",
        "vysledek hospodareni za ucetni",
        "vysledek hospodareni pred zdanenim",
    )

    for page in reader.pages:
        raw = page.extract_text() or ""
        text_chars_total += len(raw.strip())
        nraw = _norm(raw)
        if any(k in nraw for k in keywords):
            unit_sample_parts.append(raw)
            for line in raw.splitlines():
                stripped = line.strip()
                if stripped:
                    relevant_lines.append(stripped)

    if text_chars_total < 120:
        return {
            "parseStatus": "scanned_pdf_link_only",
            "pageCount": total_pages,
            "reportedUnit": "unknown",
            "unitMultiplier": 1,
            "current": {},
            "previousYear": {},
            "ratios": {},
            "balanceChecks": {},
        }

    joined_relevant = "\n".join(unit_sample_parts)
    reported_unit, raw_mult = _detect_unit(joined_relevant)
    mult = raw_mult if convert_units_to_czk else 1

    uses_comma_thousands = len(re.findall(r"\b\d{1,3},\d{3}\b", joined_relevant)) >= 5

    tot_assets_c, tot_assets_p = _match_balance_asset_row(
        relevant_lines, [r"\baktiva\s+celkem\b"], uses_comma_thousands=uses_comma_thousands
    )
    fixed_assets_c, fixed_assets_p = _match_balance_asset_row(
        relevant_lines, [r"\bb\.\s*stala\s+aktiva\b", r"^stala\s+aktiva\b"], uses_comma_thousands=uses_comma_thousands
    )
    curr_assets_c, curr_assets_p = _match_balance_asset_row(
        relevant_lines, [r"\bc\.\s*obezna\s+aktiva\b", r"^obezna\s+aktiva\b"], uses_comma_thousands=uses_comma_thousands
    )
    cash_c, cash_p = _match_balance_asset_row(
        relevant_lines, [r"c\.\s*iv\.\s*penezni\s+prostredky", r"penezni\s+prostredky\s+071\b", r"^penezni\s+prostredky\b"], uses_comma_thousands=uses_comma_thousands
    )

    tot_pasiva_c, tot_pasiva_p = _match_two_col_row(
        relevant_lines, [r"\bpasiva\s+celkem\b"], uses_comma_thousands=uses_comma_thousands
    )
    equity_c, equity_p = _match_two_col_row(
        relevant_lines, [r"\ba\.\s*vlastni\s+kapital\b", r"^vlastni\s+kapital\b"], uses_comma_thousands=uses_comma_thousands
    )
    share_cap_c, share_cap_p = _match_two_col_row(
        relevant_lines, [r"\ba\.\s*i\.\s*zakladni\s+kapital\b", r"\bzakladni\s+kapital\s+080\b"], uses_comma_thousands=uses_comma_thousands
    )
    bs_net_profit_c, bs_net_profit_p = _match_two_col_row(
        relevant_lines, [r"a\.\s*v\.\s*vysledek\s+hospodareni\s+bezneho", r"vysledek\s+hospodareni\s+bezneho\s+ucetniho\s+obdobi"], uses_comma_thousands=uses_comma_thousands
    )
    tot_liab_c, tot_liab_p = _match_two_col_row(
        relevant_lines, [r"\bcizi\s+zdroje\b", r"\bb\.\s*\+\s*c\.\s*cizi\s+zdroje\b"], uses_comma_thousands=uses_comma_thousands
    )
    lt_liab_c, lt_liab_p = _match_two_col_row(
        relevant_lines, [r"\bc\.\s*i\.\s*dlouhodobe\s+zavazky\b", r"^dlouhodobe\s+zavazky\b"], uses_comma_thousands=uses_comma_thousands
    )
    st_liab_c, st_liab_p = _match_two_col_row(
        relevant_lines, [r"\bc\.\s*ii\.\s*kratkodobe\s+zavazky\b", r"^kratkodobe\s+zavazky\b"], uses_comma_thousands=uses_comma_thousands
    )

    rev_prod_c, rev_prod_p = _match_two_col_row(
        relevant_lines, [r"i\.\s*trzby\s+z\s+prodeje\s+vyrobku\s+a\s+sluzeb", r"trzby\s+z\s+prodeje\s+vyrobku\s+a\s+sluzeb"], uses_comma_thousands=uses_comma_thousands
    )
    rev_goods_c, rev_goods_p = _match_two_col_row(
        relevant_lines, [r"ii\.\s*trzby\s+za\s+prodej\s+zbozi", r"trzby\s+za\s+prodej\s+zbozi"], uses_comma_thousands=uses_comma_thousands
    )
    net_turn_c, net_turn_p = _match_two_col_row(
        relevant_lines, [r"cisty\s+obrat\s+za\s+ucetni\s+obdobi", r"cisty\s+obrat\b"], uses_comma_thousands=uses_comma_thousands
    )
    if net_turn_c is None and (rev_prod_c is not None or rev_goods_c is not None):
        net_turn_c = (rev_prod_c or 0) + (rev_goods_c or 0)
    if net_turn_p is None and (rev_prod_p is not None or rev_goods_p is not None):
        net_turn_p = (rev_prod_p or 0) + (rev_goods_p or 0)

    pers_c, pers_p = _match_two_col_row(
        relevant_lines, [r"\bd\.\s*osobni\s+naklady\b", r"^osobni\s+naklady\b"], uses_comma_thousands=uses_comma_thousands
    )
    depr_c, depr_p = _match_two_col_row(
        relevant_lines, [r"\be\.\s*upravy\s+hodnot\s+v\s+provozni\s+oblasti\b"], uses_comma_thousands=uses_comma_thousands
    )
    op_prof_c, op_prof_p = _match_two_col_row(
        relevant_lines, [r"provozni\s+vysledek\s+hospodareni"], uses_comma_thousands=uses_comma_thousands
    )
    ebt_c, ebt_p = _match_two_col_row(
        relevant_lines, [r"vysledek\s+hospodareni\s+pred\s+zdanenim"], uses_comma_thousands=uses_comma_thousands
    )
    net_prof_c, net_prof_p = _match_two_col_row(
        relevant_lines, [r"vysledek\s+hospodareni\s+za\s+ucetni\s+obdobi"], uses_comma_thousands=uses_comma_thousands
    )
    if net_prof_c is None and bs_net_profit_c is not None:
        net_prof_c = bs_net_profit_c
    if net_prof_p is None and bs_net_profit_p is not None:
        net_prof_p = bs_net_profit_p

    current = {
        "netTurnover": _scale(net_turn_c, mult),
        "revenueProductsAndServices": _scale(rev_prod_c, mult),
        "revenueGoods": _scale(rev_goods_c, mult),
        "personnelCosts": _scale(pers_c, mult),
        "depreciationAndAmortization": _scale(depr_c, mult),
        "operatingProfit": _scale(op_prof_c, mult),
        "ebitdaApprox": _scale((op_prof_c + depr_c), mult) if (op_prof_c is not None and depr_c is not None) else None,
        "profitBeforeTax": _scale(ebt_c, mult),
        "netProfit": _scale(net_prof_c, mult),
        "totalAssets": _scale(tot_assets_c, mult),
        "fixedAssets": _scale(fixed_assets_c, mult),
        "currentAssets": _scale(curr_assets_c, mult),
        "cashAndBank": _scale(cash_c, mult),
        "totalLiabilitiesAndEquity": _scale(tot_pasiva_c, mult),
        "equity": _scale(equity_c, mult),
        "shareCapital": _scale(share_cap_c, mult),
        "totalLiabilities": _scale(tot_liab_c, mult),
        "longTermLiabilities": _scale(lt_liab_c, mult),
        "shortTermLiabilities": _scale(st_liab_c, mult),
    }

    previous_year = {
        "netTurnover": _scale(net_turn_p, mult),
        "operatingProfit": _scale(op_prof_p, mult),
        "profitBeforeTax": _scale(ebt_p, mult),
        "netProfit": _scale(net_prof_p, mult),
        "totalAssets": _scale(tot_assets_p, mult),
        "fixedAssets": _scale(fixed_assets_p, mult),
        "currentAssets": _scale(curr_assets_p, mult),
        "cashAndBank": _scale(cash_p, mult),
        "totalLiabilitiesAndEquity": _scale(tot_pasiva_p, mult),
        "equity": _scale(equity_p, mult),
        "totalLiabilities": _scale(tot_liab_p, mult),
    }

    core_found = sum(
        1 for k in ("netTurnover", "operatingProfit", "netProfit", "totalAssets", "equity")
        if current.get(k) is not None
    )
    if core_found == 0:
        parse_status = "unstructured_or_ifrs_link_only"
    elif core_found >= 4:
        parse_status = "parsed_complete"
    else:
        parse_status = "parsed_partial"

    assets_eq = None
    if tot_assets_c is not None and tot_pasiva_c is not None:
        assets_eq = abs(tot_assets_c - tot_pasiva_c) <= 2

    np_match = None
    if net_prof_c is not None and bs_net_profit_c is not None:
        np_match = abs(net_prof_c - bs_net_profit_c) <= 2

    op_margin = _safe_pct(current["operatingProfit"], current["netTurnover"])
    net_margin = _safe_pct(current["netProfit"], current["netTurnover"])
    eq_ratio = _safe_pct(current["equity"], current["totalAssets"])
    d_to_e = _safe_ratio(current["totalLiabilities"], current["equity"])
    curr_ratio = _safe_ratio(current["currentAssets"], current["shortTermLiabilities"])

    yoy_rev = None
    if current["netTurnover"] is not None and previous_year["netTurnover"] not in (None, 0):
        yoy_rev = round(((current["netTurnover"] - previous_year["netTurnover"]) / abs(previous_year["netTurnover"])) * 100.0, 2)

    yoy_np = None
    if current["netProfit"] is not None and previous_year["netProfit"] not in (None, 0):
        yoy_np = round(((current["netProfit"] - previous_year["netProfit"]) / abs(previous_year["netProfit"])) * 100.0, 2)

    health_score, health_grade = _compute_health_score(
        eq_ratio, curr_ratio, op_margin, net_margin, yoy_rev
    )

    return {
        "parseStatus": parse_status,
        "pageCount": total_pages,
        "reportedUnit": reported_unit,
        "unitMultiplier": mult,
        "current": current,
        "previousYear": previous_year,
        "ratios": {
            "operatingMarginPct": op_margin,
            "netProfitMarginPct": net_margin,
            "equityRatioPct": eq_ratio,
            "debtToEquityRatio": d_to_e,
            "currentRatio": curr_ratio,
            "yoyRevenueGrowthPct": yoy_rev,
            "yoyNetProfitGrowthPct": yoy_np,
            "financialHealthScore": health_score,
            "financialHealthGrade": health_grade,
        },
        "balanceChecks": {
            "assetsEqualLiabilitiesAndEquity": assets_eq,
            "netProfitMatchesBalanceSheet": np_match,
        },
    }
