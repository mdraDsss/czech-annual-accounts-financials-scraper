"""Czech Annual Accounts & ARES Financials Scraper (SignalCraft HQ)."""

from __future__ import annotations

import asyncio
import html
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from apify import Actor, Event

from .parser import parse_czech_financial_pdf

ARES_BASE = "https://ares.gov.cz/ekonomicke-subjekty-v-be/rest/ekonomicke-subjekty"
JUSTICE_BASE = "https://or.justice.cz"
USER_AGENT = "SignalCraftHQ-CzechFinancials/1.0 (+https://apify.com/signalcraft_hq)"


def normalize_ico(raw: str) -> str | None:
    digits = re.sub(r"\D+", "", str(raw or ""))
    if not digits or len(digits) > 8:
        return None
    return digits.zfill(8)


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_attempts: int = 3,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = await client.request(method, url, json=json_body, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_attempts:
                await asyncio.sleep(1.5 * (2 ** (attempt - 1)))
                continue
            return resp
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                await asyncio.sleep(1.5 * (2 ** (attempt - 1)))
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Request failed after {max_attempts} attempts: {url}")


async def resolve_company_names_via_ares(
    client: httpx.AsyncClient,
    names: list[str],
    max_per_name: int,
) -> list[str]:
    icos: list[str] = []
    for name in names:
        cleaned = str(name or "").strip()
        if not cleaned:
            continue
        try:
            resp = await request_with_retry(
                client,
                "POST",
                f"{ARES_BASE}/vyhledat",
                json_body={"obchodniJmeno": cleaned, "start": 0, "pocet": max_per_name},
                timeout=20.0,
            )
            if resp.status_code != 200:
                Actor.log.warning(f"ARES name search returned HTTP {resp.status_code} for '{cleaned}'")
                continue
            data = resp.json()
            for item in data.get("ekonomickeSubjekty") or []:
                ico = normalize_ico(item.get("ico", ""))
                if ico:
                    icos.append(ico)
        except Exception as exc:
            Actor.log.warning(f"ARES name search error for '{cleaned}': {exc}")
    return icos


async def fetch_ares_profile(client: httpx.AsyncClient, ico: str) -> dict[str, Any] | None:
    try:
        resp = await request_with_retry(client, "GET", f"{ARES_BASE}/{ico}", timeout=20.0)
        if resp.status_code != 200:
            return None
        data = resp.json()
        sidlo = data.get("sidlo") or {}
        nace_list = data.get("czNace") or data.get("czNace2008") or []
        regs = data.get("seznamRegistraci") or {}
        return {
            "ico": data.get("ico") or ico,
            "companyName": data.get("obchodniJmeno"),
            "dic": data.get("dic"),
            "legalFormCode": str(data.get("pravniForma")) if data.get("pravniForma") is not None else None,
            "incorporationDate": data.get("datumVzniku"),
            "nacePrimary": str(nace_list[0]) if nace_list else None,
            "naceCodes": [str(c) for c in nace_list[:10]],
            "address": sidlo.get("textovaAdresa"),
            "city": sidlo.get("nazevObce"),
            "postalCode": str(sidlo.get("psc")) if sidlo.get("psc") is not None else None,
            "vatStatus": regs.get("stavZdrojeDph"),
            "insolvencyStatus": regs.get("stavZdrojeIr"),
        }
    except Exception as exc:
        Actor.log.warning(f"ARES profile error for ICO {ico}: {exc}")
        return None


def extract_financial_doc_rows(sl_html: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_docs: set[str] = set()
    for tr in re.findall(r"<tr[^>]*>.*?</tr>", sl_html, re.S):
        link_m = re.search(
            r"vypis-sl-detail\?dokument=(\d+)&amp;subjektId=(\d+)&amp;spis=(\d+)",
            tr,
        )
        if not link_m:
            continue
        doc_id = link_m.group(1)
        if doc_id in seen_docs:
            continue
        plain = html.unescape(re.sub(r"<[^>]+>", " ", tr))
        plain = re.sub(r"\s+", " ", plain).strip()
        low = plain.lower()
        if not re.search(r"účetní závěrka|ucetni zaverka|rozvaha|výkaz zisku|vykaz zisku", low):
            continue
        seen_docs.add(doc_id)

        year_m = re.search(r"\[(\d{4})\]", plain)
        fiscal_year = int(year_m.group(1)) if year_m else None

        dates = re.findall(r"\b(\d{1,2}\.\d{1,2}\.\d{4})\b", plain)
        filing_date = dates[-1] if dates else None

        is_consolidated = bool(re.search(r"konsolidovan", low))
        is_standalone_uz = not bool(re.search(r"výroční zpráva|vyrocni zprava", low))

        rows.append(
            {
                "documentId": doc_id,
                "detailPath": link_m.group(0).replace("&amp;", "&"),
                "fiscalYear": fiscal_year,
                "filingDate": filing_date,
                "description": plain[:240],
                "isConsolidated": is_consolidated,
                "isStandaloneUz": is_standalone_uz,
            }
        )

    rows.sort(
        key=lambda r: (
            r["fiscalYear"] or 0,
            0 if r["isConsolidated"] else 1,
            1 if r["isStandaloneUz"] else 0,
            int(r["documentId"]),
        ),
        reverse=True,
    )
    return rows


def extract_pdf_attachments(detail_html: str) -> list[dict[str, Any]]:
    pdfs: list[dict[str, Any]] = []
    for href, label in re.findall(
        r'<a[^>]*href="(/ias/content/download\?id=[^"]+)"[^>]*>(.*?)</a>',
        detail_html,
        re.S,
    ):
        clean_label = html.unescape(re.sub(r"<[^>]+>", " ", label))
        clean_label = re.sub(r"\s+", " ", clean_label).strip()
        size_kb = None
        kb_m = re.search(r"\((\d+)\s*kB", clean_label, re.I)
        if kb_m:
            size_kb = int(kb_m.group(1))
        low = clean_label.lower()
        is_uz_file = bool(re.search(r"zaverk|rozvah|vykaz|ucetni|bilan|finan", low))
        pdfs.append(
            {
                "path": href.replace("&amp;", "&"),
                "label": clean_label,
                "sizeKb": size_kb,
                "isUzFile": is_uz_file,
            }
        )
    pdfs.sort(key=lambda x: (0 if x["isUzFile"] else 1, x["sizeKb"] if x["sizeKb"] is not None else 999999))
    return pdfs


async def process_company(
    ico: str,
    years_per_company: int,
    convert_units: bool,
    max_pdf_mb: int,
    include_only_parsed: bool,
    only_new: bool,
    seen_keys: set[str],
    sem: asyncio.Semaphore,
) -> list[dict[str, Any]]:
    async with sem:
        results: list[dict[str, Any]] = []
        headers = {"User-Agent": USER_AGENT, "Accept-Language": "cs,en;q=0.8"}
        async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
            ares = await fetch_ares_profile(client, ico)
            company_name = (ares or {}).get("companyName")

            search_url = f"{JUSTICE_BASE}/ias/ui/rejstrik-$firma?ico={ico}"
            resp = await request_with_retry(client, "GET", search_url, timeout=25.0)
            if resp.status_code != 200:
                Actor.log.warning(f"Justice.cz search HTTP {resp.status_code} for ICO {ico}")
                return results

            sub_m = re.search(r"vypis-sl-firma\?subjektId=(\d+)", resp.text)
            if not sub_m:
                Actor.log.info(f"No Sbirka listin link found on Justice.cz for ICO {ico}")
                return results

            sl_url = f"{JUSTICE_BASE}/ias/ui/{sub_m.group(0)}"
            sl_resp = await request_with_retry(client, "GET", sl_url, timeout=25.0)
            if sl_resp.status_code != 200:
                Actor.log.warning(f"Sbirka listin HTTP {sl_resp.status_code} for ICO {ico}")
                return results

            doc_rows = extract_financial_doc_rows(sl_resp.text)
            if not doc_rows:
                Actor.log.info(f"No annual accounts filings found for ICO {ico}")
                return results

            selected_docs: list[dict[str, Any]] = []
            seen_years: set[int | None] = set()
            for row in doc_rows:
                fy = row["fiscalYear"]
                if fy is not None and fy in seen_years:
                    continue
                seen_years.add(fy)
                selected_docs.append(row)
                if len(selected_docs) >= years_per_company:
                    break

            for doc in selected_docs:
                dedup_key = f"{ico}:{doc['documentId']}"
                if only_new and dedup_key in seen_keys:
                    continue

                detail_url = f"{JUSTICE_BASE}/ias/ui/{doc['detailPath']}"
                det_resp = await request_with_retry(client, "GET", detail_url, timeout=25.0)
                if det_resp.status_code != 200:
                    continue

                pdfs = extract_pdf_attachments(det_resp.text)
                if not pdfs:
                    continue
                chosen_pdf = pdfs[0]
                pdf_url = f"{JUSTICE_BASE}{chosen_pdf['path']}"
                size_kb = chosen_pdf["sizeKb"]

                parsed: dict[str, Any]
                if size_kb is not None and size_kb > max_pdf_mb * 1024:
                    parsed = {
                        "parseStatus": "pdf_too_large_link_only",
                        "pageCount": None,
                        "reportedUnit": "unknown",
                        "unitMultiplier": 1,
                        "current": {},
                        "previousYear": {},
                        "ratios": {},
                        "balanceChecks": {},
                    }
                else:
                    pdf_resp = await request_with_retry(client, "GET", pdf_url, timeout=45.0)
                    if pdf_resp.status_code == 200 and pdf_resp.content.startswith(b"%PDF"):
                        try:
                            parsed = parse_czech_financial_pdf(pdf_resp.content, convert_units_to_czk=convert_units)
                        except Exception as exc:
                            Actor.log.warning(f"PDF parse error for ICO {ico} doc {doc['documentId']}: {exc}")
                            parsed = {
                                "parseStatus": "pdf_parse_error_link_only",
                                "pageCount": None,
                                "reportedUnit": "unknown",
                                "unitMultiplier": 1,
                                "current": {},
                                "previousYear": {},
                                "ratios": {},
                                "balanceChecks": {},
                            }
                    else:
                        parsed = {
                            "parseStatus": "pdf_download_unavailable",
                            "pageCount": None,
                            "reportedUnit": "unknown",
                            "unitMultiplier": 1,
                            "current": {},
                            "previousYear": {},
                            "ratios": {},
                            "balanceChecks": {},
                        }

                if include_only_parsed and not parsed["parseStatus"].startswith("parsed_"):
                    continue

                curr = parsed.get("current") or {}
                ratios = parsed.get("ratios") or {}

                record: dict[str, Any] = {
                    "country": "CZ",
                    "ico": ico,
                    "companyName": company_name,
                    "dic": (ares or {}).get("dic"),
                    "legalFormCode": (ares or {}).get("legalFormCode"),
                    "incorporationDate": (ares or {}).get("incorporationDate"),
                    "nacePrimary": (ares or {}).get("nacePrimary"),
                    "naceCodes": (ares or {}).get("naceCodes") or [],
                    "address": (ares or {}).get("address"),
                    "city": (ares or {}).get("city"),
                    "postalCode": (ares or {}).get("postalCode"),
                    "vatStatus": (ares or {}).get("vatStatus"),
                    "insolvencyStatus": (ares or {}).get("insolvencyStatus"),
                    "fiscalYear": doc["fiscalYear"],
                    "filingDate": doc["filingDate"],
                    "statementType": "consolidated" if doc["isConsolidated"] else "individual",
                    "documentId": doc["documentId"],
                    "documentLabel": chosen_pdf["label"],
                    "pdfSizeKb": size_kb,
                    "pageCount": parsed.get("pageCount"),
                    "currency": "CZK",
                    "reportedUnit": parsed.get("reportedUnit"),
                    "unitsNormalizedToWholeCzk": convert_units,
                    "parseStatus": parsed["parseStatus"],
                    "netTurnover": curr.get("netTurnover"),
                    "operatingProfit": curr.get("operatingProfit"),
                    "ebitdaApprox": curr.get("ebitdaApprox"),
                    "profitBeforeTax": curr.get("profitBeforeTax"),
                    "netProfit": curr.get("netProfit"),
                    "totalAssets": curr.get("totalAssets"),
                    "fixedAssets": curr.get("fixedAssets"),
                    "currentAssets": curr.get("currentAssets"),
                    "cashAndBank": curr.get("cashAndBank"),
                    "equity": curr.get("equity"),
                    "shareCapital": curr.get("shareCapital"),
                    "totalLiabilities": curr.get("totalLiabilities"),
                    "longTermLiabilities": curr.get("longTermLiabilities"),
                    "shortTermLiabilities": curr.get("shortTermLiabilities"),
                    "operatingMarginPct": ratios.get("operatingMarginPct"),
                    "netProfitMarginPct": ratios.get("netProfitMarginPct"),
                    "equityRatioPct": ratios.get("equityRatioPct"),
                    "debtToEquityRatio": ratios.get("debtToEquityRatio"),
                    "currentRatio": ratios.get("currentRatio"),
                    "yoyRevenueGrowthPct": ratios.get("yoyRevenueGrowthPct"),
                    "yoyNetProfitGrowthPct": ratios.get("yoyNetProfitGrowthPct"),
                    "financialHealthScore": ratios.get("financialHealthScore"),
                    "financialHealthGrade": ratios.get("financialHealthGrade"),
                    "previousYear": parsed.get("previousYear") or {},
                    "balanceChecks": parsed.get("balanceChecks") or {},
                    "sbirkaListinUrl": sl_url,
                    "documentDetailUrl": detail_url,
                    "pdfUrl": pdf_url,
                    "scrapedAt": datetime.now(timezone.utc).isoformat(),
                }
                seen_keys.add(dedup_key)
                results.append(record)

        return results


async def main() -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}

        raw_icos = actor_input.get("companyIds") or []
        raw_names = actor_input.get("companyNames") or []
        max_per_name = max(1, min(20, int(actor_input.get("maxCompaniesPerName", 3))))
        years_per_company = max(1, min(5, int(actor_input.get("yearsPerCompany", 1))))
        convert_units = bool(actor_input.get("convertUnitsToCzk", True))
        max_pdf_mb = max(5, min(100, int(actor_input.get("maxPdfSizeMb", 25))))
        include_only_parsed = bool(actor_input.get("includeOnlyParsed", False))
        only_new = bool(actor_input.get("onlyNew", False))
        state_key = str(actor_input.get("stateKey") or "CZECH_ACCOUNTS_SEEN_KEYS").strip()
        max_concurrency = max(1, min(5, int(actor_input.get("maxConcurrency", 2))))

        if not raw_icos and not raw_names:
            raw_icos = ["26502275"]

        seen_keys: set[str] = set()
        if only_new:
            saved_state = await Actor.get_value(state_key)
            if isinstance(saved_state, list):
                seen_keys = {str(x) for x in saved_state}

        async def persist_state(_event_data: Any = None) -> None:
            if only_new:
                await Actor.set_value(state_key, sorted(seen_keys))

        Actor.on(Event.ABORTING, persist_state)
        Actor.on(Event.MIGRATING, persist_state)

        target_icos: list[str] = []
        for raw in raw_icos:
            norm = normalize_ico(raw)
            if norm and norm not in target_icos:
                target_icos.append(norm)

        if raw_names:
            async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
                resolved = await resolve_company_names_via_ares(client, raw_names, max_per_name)
                for ico in resolved:
                    if ico not in target_icos:
                        target_icos.append(ico)

        Actor.log.info(f"Starting Czech Annual Accounts extraction for {len(target_icos)} company ICO(s)")

        sem = asyncio.Semaphore(max_concurrency)
        tasks = [
            process_company(
                ico=ico,
                years_per_company=years_per_company,
                convert_units=convert_units,
                max_pdf_mb=max_pdf_mb,
                include_only_parsed=include_only_parsed,
                only_new=only_new,
                seen_keys=seen_keys,
                sem=sem,
            )
            for ico in target_icos
        ]

        total_pushed = 0
        for coro in asyncio.as_completed(tasks):
            try:
                rows = await coro
                if rows:
                    await Actor.push_data(rows)
                    total_pushed += len(rows)
            except Exception as exc:
                Actor.log.error(f"Company processing failed: {exc}")

        await persist_state()
        Actor.log.info(f"Completed extraction. Total annual account records pushed: {total_pushed}")
