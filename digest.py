"""Morning digest: validated facts, optional local prioritization, Telegram delivery."""
from __future__ import annotations

import argparse
import csv
from html import escape
import json
import os
import re
import sys
import urllib.request
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
import business

ROOT = Path(__file__).resolve().parent
HEADERS = ("date","sku","orders","revenue","ad_spend","stock")
AD_LIMIT = 15
STOCK_LIMIT = 7
DROP_LIMIT = -30
MIN_BASE_ORDERS = 5

@dataclass(frozen=True)
class Row:
    date: date
    sku: str
    orders: int
    revenue: int
    ad_spend: int
    stock: int

def load_csv(path: Path) -> list[Row]:
    rows, seen = [], set()
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != HEADERS:
            raise ValueError(f"CSV: нужны столбцы {', '.join(HEADERS)}")
        for line, item in enumerate(reader, 2):
            try:
                if None in item or any(v is None for v in item.values()):
                    raise ValueError("неверное количество столбцов")
                day = date.fromisoformat(item["date"])
                sku = item["sku"].strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", sku):
                    raise ValueError("неверный SKU")
                numbers = [int(item[k]) for k in HEADERS[2:]]
                if any(n < 0 for n in numbers):
                    raise ValueError("отрицательное число")
                if (day, sku) in seen:
                    raise ValueError("дубликат даты и SKU")
                seen.add((day, sku))
                rows.append(Row(day, sku, *numbers))
            except (ValueError, KeyError) as exc:
                raise ValueError(f"строка {line}: {exc}") from None
    if not rows:
        raise ValueError("CSV пуст")
    return rows

def load_product_names(path: Path) -> dict[str, str]:
    names = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != ("sku", "name"):
            raise ValueError("Справочник: нужны столбцы sku, name")
        for line, item in enumerate(reader, 2):
            sku = (item.get("sku") or "").strip()
            name = (item.get("name") or "").strip()
            if (None in item or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", sku)
                    or not (1 <= len(name) <= 70) or not name.isprintable()
                    or sku in names):
                raise ValueError(f"Справочник: неверная запись или дубликат, строка {line}")
            names[sku] = name
    return names

def analyze(rows: list[Row], names: dict[str, str] | None = None, *, thresholds=None, economics=None) -> dict:
    names = names or {}
    thresholds = thresholds or {}
    economics = economics or {}
    contributions = {}
    days = sorted({r.date for r in rows})
    if len(days) not in (2,3) or days[-1]-days[0] != timedelta(days=len(days)-1):
        raise ValueError("нужны 2–3 последовательных завершённых дня")
    by_sku: dict[str,list[Row]] = {}
    for r in rows:
        by_sku.setdefault(r.sku,[]).append(r)
    alerts = []
    for sku, records in by_sku.items():
        records.sort(key=lambda r:r.date)
        if [r.date for r in records] != days:
            raise ValueError(f"{sku}: неполные данные по датам")
        latest = records[-1]
        limit = thresholds.get(sku, business.Thresholds())
        costs = economics.get((latest.date, sku))
        contribution = costs.contribution(latest.revenue,latest.ad_spend) if costs is not None else None
        contributions[sku] = contribution
        baseline = mean(r.orders for r in records[:-1])
        rate = mean(r.orders for r in records)
        delta = (latest.orders / baseline - 1)*100 if baseline else None
        cover = latest.stock/rate if rate else None
        ad_share = latest.ad_spend/latest.revenue*100 if latest.revenue else None
        signals = []
        severity = 2
        if cover is not None and cover < limit.stock_days:
            signals.append("stock")
            severity = 0 if latest.stock == 0 else 1
        if latest.ad_spend>0 and latest.revenue==0:
            signals.append("ad_no_sales")
            severity = min(severity,1)
        elif ad_share is not None and ad_share>limit.ad_share:
            signals.append("ad_high")
        if baseline>=limit.min_orders and delta is not None and delta<=-limit.drop_percent:
            signals.append("sales_drop")
        if contribution is not None and contribution < 0:
            signals.append("negative_contribution")
            severity = min(severity, 1)
        if signals:
            alerts.append({"sku":sku,"severity":severity,"signals":signals,
                "orders":latest.orders,"baseline":baseline,"orders_delta_pct":delta,
                "stock":latest.stock,"days_left":cover,"revenue":latest.revenue,
                "ad_spend":latest.ad_spend,"ad_share_pct":ad_share,"thresholds":asdict(limit),
                "contribution":contribution})
            if sku in names:
                alerts[-1]["name"] = names[sku]
    alerts.sort(key=lambda a:(a["severity"],-len(a["signals"]),-a["revenue"],a["sku"]))
    current = [r for r in rows if r.date==days[-1]]
    covered = sum(v is not None for v in contributions.values())
    total_contribution = sum(v for v in contributions.values() if v is not None) if covered == len(by_sku) else None
    previous = [r for r in rows if r.date==days[-2]]
    return {"date":days[-1].isoformat(),"total_skus":len(by_sku),
            "total_revenue":sum(r.revenue for r in current),"total_orders":sum(r.orders for r in current),
            "total_ads":sum(r.ad_spend for r in current),"alerts":alerts,
            "economics_covered":covered,"total_contribution":total_contribution,"contribution_by_sku":contributions,
            "previous_day":{"date":days[-2].isoformat(),"revenue":sum(r.revenue for r in previous),
                            "orders":sum(r.orders for r in previous),"ads":sum(r.ad_spend for r in previous)}}

def history(rows: list[Row], names: dict[str, str] | None = None, *, thresholds=None, economics=None) -> dict:
    days=sorted({r.date for r in rows})
    if len(days)<3:
        return {"available":False,"new":[],"ongoing":[],"cleared":[],"not_comparable":[]}
    current=analyze(rows,names,thresholds=thresholds,economics=economics)
    previous=analyze([r for r in rows if r.date<days[-1]],names,thresholds=thresholds,economics=economics)
    def pairs(report):
        return {(a["sku"],sig) for a in report["alerts"] for sig in a["signals"]}
    now,before=pairs(current),pairs(previous)
    # A missing expense record is not proof that a negative margin disappeared.
    unknown={(sku,signal) for sku,signal in now|before if signal=="negative_contribution"
             and (current["contribution_by_sku"].get(sku) is None
                  or previous["contribution_by_sku"].get(sku) is None)}
    now-=unknown
    before-=unknown
    def rows_for(items):
        return [{"sku":sku,"signal":sig,**({"name":names[sku]} if names and sku in names else {})} for sku,sig in sorted(items)]
    return {"available":True,"new":rows_for(now-before),"ongoing":rows_for(now&before),"cleared":rows_for(before-now),
            "previous_date":previous["date"],"not_comparable":rows_for(unknown)}

def post_json(url: str, payload: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload,ensure_ascii=False).encode(),headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=timeout) as response:
        return json.load(response)

def validate_order(data: dict, alerts: list[dict]) -> list[str]:
    if not isinstance(data,dict) or set(data)!={"order"} or not isinstance(data["order"],list):
        raise ValueError("формат ответа модели")
    order=data["order"]
    if not all(isinstance(s,str) for s in order):
        raise ValueError("нестроковый SKU")
    lookup={a["sku"]:a["severity"] for a in alerts}
    if len(order)!=len(lookup) or set(order)!=set(lookup):
        raise ValueError("модель изменила перечень SKU")
    if [lookup[s] for s in order]!=sorted(lookup.values()):
        raise ValueError("модель изменила порядок уровней срочности")
    return order

def rank(alerts: list[dict], model: str | None) -> tuple[list[dict],str]:
    if not model or not alerts:
        return alerts,"rules"
    if model.endswith(":cloud"):
        raise ValueError("выберите локальную модель Ollama, а не :cloud")
    prompt=(ROOT/"docs/prompt.txt").read_text(encoding="utf-8")
    try:
        raw = post_json("http://127.0.0.1:11434/api/generate",{
            "model":model,"prompt":prompt+"\n\n"+json.dumps(alerts,ensure_ascii=False),
            "format":{"type":"object","properties":{"order":{"type":"array","items":{"type":"string"}}},"required":["order"],"additionalProperties":False},
            "stream":False,"options":{"temperature":0}},timeout=45)
        order=validate_order(json.loads(raw["response"]),alerts)
        lookup={a["sku"]:a for a in alerts}
        return [lookup[s] for s in order],"ai"
    except (OSError,ValueError,KeyError,TypeError):
        return alerts,"fallback"

def money(value: int) -> str:
    return f"{value:,}".replace(","," ")+" ₽"

def amount(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".",",")

def trend(current: int, previous: int) -> str:
    if previous == 0:
        return "нет базы"
    delta=(current-previous)/previous*100
    if abs(delta)<0.05:
        return "0,0%"
    return ("+" if delta>0 else "−")+amount(abs(delta))+"%"

def render(report: dict, ordered: list[dict], *, html: bool = False) -> str:
    # Telegram HTML is generated only from trusted tags and escaped text.
    def raw(text: str) -> str:
        return escape(text,quote=False) if html else text
    def bold(text: str) -> str:
        return f"<b>{raw(text)}</b>" if html else text
    def italic(text: str) -> str:
        return f"<i>{raw(text)}</i>" if html else text

    previous=report["previous_day"]
    revenue=report["total_revenue"]
    adr=amount(report["total_ads"]/revenue*100)+"%" if revenue else "нет выручки"
    counts=[sum(a["severity"]==i for a in ordered) for i in range(3)]
    quality=report.get("data_quality",{})
    hist=report.get("history",{})
    economic=report.get("total_contribution")
    lines=[
        "☀️ "+bold("Утренняя сводка"),
        italic(f"{report['date']} · учебные данные"),
        "",
        bold("📊 Итоги дня"),
        raw(f"Оборот: {money(revenue)}  ({trend(revenue,previous['revenue'])})"),
        raw(f"Заказы: {report['total_orders']}  ({trend(report['total_orders'],previous['orders'])})"),
        raw(f"Реклама: {money(report['total_ads'])}  ({trend(report['total_ads'],previous['ads'])})"),
        raw(f"ДРР магазина: {adr}"),
        raw(f"Маржинальный результат: {money(economic)}" if economic is not None else f"Маржинальный результат: нет полных затрат ({report.get('economics_covered',0)}/{report['total_skus']})"),
        italic(f"Изменения к {previous['date']}"),
        "",
        bold(f"⚡ Внимания требуют {len(ordered)} из {report['total_skus']} товаров"),
        raw(f"🔴 {counts[0]} критично  ·  🟠 {counts[1]} срочно  ·  🟡 {counts[2]} проверить"),
        "",
    ]
    if quality.get("stale") or quality.get("missing_skus"):
        pos=2
        if quality.get("stale"):
            lines.insert(pos,raw(f"⚠️ Таблица устарела: {quality['age_days']} дн. от даты запуска."));pos+=1
        if quality.get("missing_skus"):
            lines.insert(pos,raw(f"⚠️ Нет товаров справочника: {len(quality['missing_skus'])}."))
    if hist.get("available"):
        lines.extend([bold("🔄 Изменения сигналов"),raw(f"Новые: {len(hist['new'])} · сохраняются: {len(hist['ongoing'])} · больше не срабатывают: {len(hist['cleared'])}"),""])
        if hist.get("not_comparable"):
            lines.append(raw(f"Не сравнить из-за отсутствующих затрат: {len(hist['not_comparable'])}."))
            lines.append("")
        if hist["cleared"]:
            descriptions={"stock":"запас", "ad_high":"ДРР", "ad_no_sales":"реклама без выручки", "sales_drop":"просадка", "negative_contribution":"отрицательный результат"}
            cleared=[(f"{item['name']} ({item['sku']})" if item.get("name") else item["sku"])+": "+descriptions[item["signal"]] for item in hist["cleared"]]
            lines.append(raw("Сигналы больше не срабатывают: "+"; ".join(cleared[:3])+ (f"; ещё {len(cleared)-3}" if len(cleared)>3 else "")+"."))
            lines.append("")
    elif hist:
        lines.extend([italic("Для сравнения сигналов нужно 3 завершённых дня."),""])
    if not ordered:
        lines.append("🟢 По заданным порогам проблем нет.")
    for i,a in enumerate(ordered[:5],1):
        icon=("🔴","🟠","🟡")[a["severity"]]
        titles={"stock":"Нет товара" if a["stock"]==0 else "Риск дефицита",
                "ad_no_sales":"Расход без выручки","ad_high":"Высокая ДРР","sales_drop":"Просадка заказов",
                "negative_contribution":"Отрицательный маржинальный результат"}
        label = f"{a['name']} ({a['sku']})" if a.get("name") else a["sku"]
        lines.append(icon+" "+bold(f"{label} · {titles[a['signals'][0]]}"))
        facts=[]; actions=[]
        limits=a.get("thresholds",{})
        if hist.get("available"):
            new=sum(x["sku"]==a["sku"] for x in hist["new"]); ongoing=sum(x["sku"]==a["sku"] for x in hist["ongoing"])
            lines.append(italic(f"Новые: {new}, сохраняются: {ongoing}"))
        for signal in a["signals"]:
            if signal=="stock":
                facts.append(f"Остаток: {a['stock']} шт. · запас ≈ {amount(a['days_left'])} дн. (порог {amount(limits.get('stock_days',STOCK_LIMIT),0)} дн.)")
                actions.append("Проверить склад и срок поставки")
            elif signal=="ad_no_sales":
                facts.append(f"Реклама: {money(a['ad_spend'])} · выручка: 0 ₽")
                actions.append("Проверить кампанию; решить вопрос о паузе")
            elif signal=="ad_high":
                facts.append(f"ДРР: {amount(a['ad_share_pct'])}% (порог {amount(limits.get('ad_share',AD_LIMIT))}%)")
                actions.append("Проверить маржу, комиссии и ставки")
            elif signal=="negative_contribution":
                facts.append(f"Маржинальный результат: {money(a['contribution'])}")
                actions.append("Проверить цену и переменные расходы")
            else:
                facts.append(f"Заказы: {a['orders']} при среднем {amount(a['baseline'])} ({trend(a['orders'],a['baseline'])})")
                actions.append("Проверить наличие, цену и трафик")
        lines.extend(raw(fact) for fact in facts)
        lines.append(bold("Что сделать:")+" "+raw("; ".join(actions)+"."))
        lines.append("")
    if len(ordered)>5:
        lines.append(raw(f"Ещё {len(ordered)-5} SKU в полном JSON-отчёте."))
    lines.append(italic("ДРР — доля расходов на рекламу, не прибыль. Маржинальный результат — до налогов и постоянных затрат."))
    return "\n".join(lines)

def send_telegram(token: str, chat_id: str, text: str, *, html: bool = False) -> int:
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+",token) or not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]+",chat_id):
        raise ValueError("неверный формат токена или chat_id")
    if not text or len(text)>4096:
        raise ValueError("текст должен содержать 1–4096 символов")
    try:
        payload={"chat_id":chat_id,"text":text}
        if html:
            payload["parse_mode"]="HTML"
        response=post_json(f"https://api.telegram.org/bot{token}/sendMessage",payload,timeout=15)
        if response.get("ok") is not True:
            raise RuntimeError("Telegram отклонил сообщение")
        return int(response["result"]["message_id"])
    except (OSError,KeyError,TypeError,ValueError,AttributeError):
        raise RuntimeError("Не удалось подтвердить отправку Telegram. Проверьте сеть и настройки; не повторяйте вслепую.") from None

def main() -> int:
    # UTF-8 for redirected console output on Windows as well as Linux.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv",type=Path,default=ROOT/"data/sales.csv")
    parser.add_argument("--output",type=Path,default=ROOT/"outputs")
    parser.add_argument("--products",type=Path,help="CSV-справочник sku,name; необязательно для своих данных")
    parser.add_argument("--thresholds",type=Path,help="Пороги по SKU")
    parser.add_argument("--economics",type=Path,help="Переменные расходы за день по SKU")
    parser.add_argument("--as-of",type=date.fromisoformat,default=date.today(),help="Дата запуска для проверки свежести")
    parser.add_argument("--ollama-model",help="опциональная локальная модель")
    parser.add_argument("--send",action="store_true",help="реально отправить в Telegram")
    args=parser.parse_args()
    try:
        catalog=args.products
        if catalog is None and args.csv.resolve()==(ROOT/"data/sales.csv").resolve():
            catalog=ROOT/"data/products.csv"
        names=load_product_names(catalog) if catalog else {}
        demo=args.csv.resolve()==(ROOT/"data/sales.csv").resolve()
        thresholds_path=args.thresholds or (ROOT/"data/thresholds.csv" if demo else None)
        economics_path=args.economics or (ROOT/"data/economics.csv" if demo else None)
        thresholds=business.load_thresholds(thresholds_path) if thresholds_path else {}
        economics=business.load_economics(economics_path) if economics_path else {}
        rows=load_csv(args.csv)
        report=analyze(rows,names,thresholds=thresholds,economics=economics)
        report["data_quality"]=business.data_quality(rows,as_of=args.as_of,expected_skus=names)
        report["history"]=history(rows,names,thresholds=thresholds,economics=economics)
        ordered,mode=rank(report["alerts"],args.ollama_model)
        report["ranking_mode"]=mode
        report["ordered_skus"]=[a["sku"] for a in ordered]
        message=render(report,ordered)
        html_message=render(report,ordered,html=True)
        args.output.mkdir(parents=True,exist_ok=True)
        (args.output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        (args.output/"digest.txt").write_text(message+"\n",encoding="utf-8")
        (args.output/"digest.html").write_text(html_message+"\n",encoding="utf-8")
        print(message)
        print(f"\nРежим: {mode}; отчёт сохранён: {args.output}")
        if args.send:
            mid=send_telegram(os.environ.get("TELEGRAM_BOT_TOKEN",""),os.environ.get("TELEGRAM_CHAT_ID",""),html_message,html=True)
            print(f"Telegram подтвердил отправку: message_id={mid}")
        else:
            print("Предпросмотр: отправки не было. Для отправки добавьте --send.")
        return 0
    except (ValueError,RuntimeError,OSError) as exc:
        # File errors can be shown; the Telegram wrapper never includes token or URL.
        print(f"Ошибка: {exc}",file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
