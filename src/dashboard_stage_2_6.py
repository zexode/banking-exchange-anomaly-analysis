from pathlib import Path
import json
import html
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.io import to_html

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "processed"
REPORTS = ROOT / "reports"
REPORTS.mkdir(parents=True, exist_ok=True)

bank = pd.read_csv(DATA / "bank_transactions.csv", parse_dates=["date"])
monthly = pd.read_csv(DATA / "integrated_monthly.csv", parse_dates=["month"])
crypto = pd.read_csv(DATA / "binance_spot.csv", parse_dates=["date"])
news = pd.read_csv(DATA / "news_monthly.csv", parse_dates=["month"])
flags = pd.read_csv(DATA / "transaction_anomaly_flags.csv")
sec = pd.read_csv(DATA / "sec_report_metrics.csv", parse_dates=["filed_date", "report_date"])
tests = pd.read_csv(DATA / "monthly_hypothesis_tests.csv")

start_month = str(monthly["month"].min().to_period("M"))
end_month = str(monthly["month"].max().to_period("M"))
monthly["month_key"] = monthly["month"].dt.strftime("%Y-%m")
if len(monthly) != 24 or tests["n_months"].min() != 23:
    raise ValueError("Для обзора нужно 24 общих месяца, а H2 должна содержать 23 полных месяца")

bank["month_key"] = bank["date"].dt.strftime("%Y-%m")
bank_window = bank[bank["month_key"].between(start_month, end_month)].copy()
flag_ids = set(flags["transaction_number"].dropna().astype(str))
bank_window["isolation_forest_flag"] = bank_window["transaction_number"].astype(str).isin(flag_ids)
bank_window["category_view"] = bank_window["category"].fillna("Не указано").astype(str)
bank_window["type_view"] = bank_window["transaction_type"].fillna("Не указано").astype(str)

crypto = crypto.sort_values(["symbol", "date"]).copy()
crypto["daily_return"] = crypto.groupby("symbol")["close"].pct_change()
crypto["month_key"] = crypto["date"].dt.strftime("%Y-%m")
crypto_month = crypto.dropna(subset=["daily_return"]).groupby(["month_key", "symbol"], as_index=False).agg(
    volatility=("daily_return", "std")
)
market_points = {}
for symbol in sorted(crypto_month["symbol"].unique()):
    joined = crypto_month[crypto_month["symbol"] == symbol].merge(
        monthly[["month_key", "bank_count", "amount_abs_mean", "amount_abs_sum"]],
        on="month_key", how="inner", validate="one_to_one"
    ).sort_values("month_key")
    market_points[symbol] = joined[["month_key", "volatility", "bank_count", "amount_abs_mean", "amount_abs_sum"]].to_dict("records")

bank_monthly = monthly[["month_key", "bank_count", "amount_abs_mean", "amount_abs_sum"]].copy()
monthly_for_dashboard = monthly[["month_key", "bank_count", "amount_abs_mean", "amount_abs_sum", "news_count"]].copy()

# 1. Динамика банковской активности: число операций и средняя абсолютная сумма.
fig1 = make_subplots(specs=[[{"secondary_y": True}]])
fig1.add_trace(go.Bar(
    x=bank_monthly["month_key"], y=bank_monthly["bank_count"], name="Число операций",
    marker_color="#3977a8", opacity=0.82,
    customdata=np.column_stack([bank_monthly["amount_abs_sum"], bank_monthly["amount_abs_mean"]]),
    hovertemplate="Месяц: %{x}<br>Операций: %{y}<br>Сумма модулей: %{customdata[0]:,.2f}<br>Средняя сумма: %{customdata[1]:,.2f}<extra></extra>"
), secondary_y=False)
fig1.add_trace(go.Scatter(
    x=bank_monthly["month_key"], y=bank_monthly["amount_abs_mean"], name="Средняя абсолютная сумма",
    mode="lines+markers", line={"color":"#d17a22", "width":2}, marker={"size":7},
    hovertemplate="Месяц: %{x}<br>Средняя абсолютная сумма: %{y:,.2f}<extra></extra>"
), secondary_y=True)
fig1.update_layout(title="1. Динамика банковских операций", height=390, hovermode="x unified", legend={"orientation":"h","y":1.12})
fig1.update_xaxes(title="Календарный месяц")
fig1.update_yaxes(title="Количество операций", secondary_y=False)
fig1.update_yaxes(title="Средняя сумма операции", secondary_y=True)

# 2. Состав операций и срабатываний Isolation Forest в том же периоде.
def grouped_breakdown(column):
    table = bank_window.groupby(column, dropna=False).agg(
        operations=("transaction_number", "size"),
        flagged=("isolation_forest_flag", "sum"),
    ).sort_values("operations", ascending=False).head(15)
    return {"labels":table.index.astype(str).tolist(), "operations":table.operations.astype(int).tolist(), "flagged":table.flagged.astype(int).tolist()}

breakdown = {"Категория":grouped_breakdown("category_view"), "Тип операции":grouped_breakdown("type_view")}
default_breakdown = breakdown["Категория"]
fig2 = go.Figure()
fig2.add_trace(go.Bar(x=default_breakdown["labels"], y=default_breakdown["operations"], name="Все операции", marker_color="#7ba6c8"))
fig2.add_trace(go.Bar(x=default_breakdown["labels"], y=default_breakdown["flagged"], name="Флаги Isolation Forest", marker_color="#cf654f"))
fig2.update_layout(title=f"2. Разрез по категории · {start_month} — {end_month}", barmode="group", height=420,
                   xaxis_title="Категория", yaxis_title="Число операций", legend={"orientation":"h","y":1.12})

# 3. Волатильность по каждой паре Binance относительно выбранного банковского показателя.
colors = {"BTCUSDT":"#e39a24", "ETHUSDT":"#5865a8", "BNBUSDT":"#27a17d"}
metric_labels = {"bank_count":"Число операций", "amount_abs_mean":"Средняя абсолютная сумма", "amount_abs_sum":"Сумма абсолютных операций"}
fig3 = go.Figure()
for symbol, points in market_points.items():
    fig3.add_trace(go.Scatter(
        x=[row["volatility"] for row in points],
        y=[row["amount_abs_mean"] for row in points],
        customdata=[[row["month_key"], row["bank_count"], row["amount_abs_sum"]] for row in points],
        mode="markers", name=symbol, marker={"size":10,"color":colors.get(symbol,"#777")},
        hovertemplate="Месяц: %{customdata[0]}<br>Месячная волатильность: %{x:.4f}<br>Банковский показатель: %{y:,.2f}<br>Операций: %{customdata[1]}<br>Сумма абсолютных операций: %{customdata[2]:,.2f}<extra>%{fullData.name}</extra>"
    ))
fig3.update_layout(title="3. Волатильность Binance и банковский показатель", height=430,
                   xaxis_title="Стандартное отклонение дневной доходности за месяц", yaxis_title=metric_labels["amount_abs_mean"],
                   hovermode="closest", legend={"orientation":"h","y":1.12})

# 4. Число публикаций и банковский показатель по общим месяцам.
fig4 = go.Figure(go.Scatter(
    x=monthly_for_dashboard["news_count"], y=monthly_for_dashboard["amount_abs_mean"],
    customdata=monthly_for_dashboard["month_key"], mode="markers",
    marker={"size":10,"color":"#6e58a5","opacity":0.8},
    hovertemplate="Месяц: %{customdata}<br>Статей: %{x:,}<br>Банковский показатель: %{y:,.2f}<extra></extra>"
))
fig4.update_layout(title="4. Число финансовых статей и банковский показатель", height=430,
                   xaxis_title="Число статей за месяц", yaxis_title=metric_labels["amount_abs_mean"])

# 5. Матрица ранговых связей H2; значимость уже посчитана перестановочным тестом и Holm в п. 2.4.
factor_order = ["volatility_btcusdt", "volatility_ethusdt", "volatility_bnbusdt", "news_count"]
factor_names = {"volatility_btcusdt":"Волатильность BTC", "volatility_ethusdt":"Волатильность ETH",
                "volatility_bnbusdt":"Волатильность BNB", "news_count":"Количество статей"}
metric_order = ["bank_count", "amount_abs_sum", "amount_abs_mean"]
metric_names = {"bank_count":"Число операций", "amount_abs_sum":"Сумма операций", "amount_abs_mean":"Средняя сумма"}
heat = tests.pivot(index="factor", columns="bank_metric", values="spearman_rho").reindex(index=factor_order, columns=metric_order)
pvals = tests.pivot(index="factor", columns="bank_metric", values="holm_p").reindex(index=factor_order, columns=metric_order)
heat_text = [[f"ρ={heat.loc[f,m]:.2f}" + ("*" if pvals.loc[f,m] < 0.05 else "") for m in metric_order] for f in factor_order]
heat_custom = [[pvals.loc[f,m] for m in metric_order] for f in factor_order]
fig5 = go.Figure(go.Heatmap(
    z=heat.to_numpy(), x=[metric_names[x] for x in metric_order], y=[factor_names[x] for x in factor_order],
    zmin=-1,zmax=1,zmid=0, colorscale="RdBu", reversescale=True,
    text=heat_text, texttemplate="%{text}", customdata=heat_custom,
    hovertemplate="Фактор: %{y}<br>Показатель: %{x}<br>ρ Спирмена: %{z:.3f}<br>p Holm: %{customdata:.4f}<extra></extra>",
    colorbar={"title":"ρ Спирмена"}
))
fig5.update_layout(title="5. Проверка гипотезы H2: ранговые связи за 23 полных месяца", height=430,
                   xaxis_title="Банковский показатель", yaxis_title="Внешний фактор")

# 6. Временная шкала раскрытий SEC; финансовые значения не смешиваются на одной шкале.
sec = sec.sort_values("filed_date").copy()
sec["assets_trillion"] = sec["Assets"] / 1e12
sec["liabilities_trillion"] = sec["Liabilities"] / 1e12
sec["net_income_billion"] = sec["NetIncomeLoss"] / 1e9
fig6 = go.Figure()
for form, color in [("10-Q", "#398b78"), ("10-K", "#ba6b42")]:
    part = sec[sec["form"] == form]
    fig6.add_trace(go.Scatter(
        x=part["filed_date"].dt.strftime("%Y-%m-%d"), y=[form] * len(part), name=form,
        mode="markers", marker={"size":12,"color":color},
        customdata=np.column_stack([part["report_date"].dt.strftime("%Y-%m-%d"), part["assets_trillion"], part["liabilities_trillion"], part["net_income_billion"]]),
        hovertemplate="Дата подачи: %{x}<br>Отчётный период до: %{customdata[0]}<br>Активы: %{customdata[1]:.3f} трлн USD<br>Обязательства: %{customdata[2]:.3f} трлн USD<br>Чистая прибыль, как указана в источнике: %{customdata[3]:.2f} млрд USD<extra>%{fullData.name}</extra>"
    ))
fig6.update_layout(title="6. Даты раскрытия отчётности JPMorgan Chase в SEC", height=350,
                   xaxis_title="Дата подачи документа", yaxis_title="Тип формы", legend={"orientation":"h","y":1.12})

figures = [("bank-chart",fig1),("breakdown-chart",fig2),("market-chart",fig3),("news-chart",fig4),("hypothesis-chart",fig5),("sec-chart",fig6)]
html_figures = []
for index, (div_id, figure) in enumerate(figures):
    html_figures.append(to_html(figure, full_html=False, include_plotlyjs=("inline" if index == 0 else False), div_id=div_id,
                                config={"displaylogo":False,"responsive":True,"scrollZoom":True}))

transactions = bank_window[["month_key","category_view","type_view","isolation_forest_flag"]].to_dict("records")
month_records = monthly_for_dashboard.to_dict("records")
sec_records = sec[["filed_date","form"]].assign(filed_date=sec["filed_date"].dt.strftime("%Y-%m-%d")).to_dict("records")
json_data = {"months":month_records,"transactions":transactions,"breakdown":breakdown,
             "market":market_points,"sec":sec_records,"metrics":metric_labels}
json_text = json.dumps(json_data, ensure_ascii=False, separators=(",",":" )).replace("</", "<\\/")

summary = {
    "period_start":start_month,"period_end":end_month,"common_months":int(len(monthly)),"h2_complete_months":int(tests["n_months"].min()),"h2_period_end":"2022-11",
    "bank_transactions_in_period":int(len(bank_window)),"isolation_forest_flags_in_period":int(bank_window["isolation_forest_flag"].sum()),
    "sec_filings":int(len(sec)),"significant_associations_after_holm":int(tests["significant_after_holm_005"].astype(bool).sum()),
    "h2_supported":bool(tests["significant_after_holm_005"].astype(bool).any()),
    "fraud_accuracy_available":False,"dashboard_views":6,
    "dashboard_file":"reports/2_6_interactive_dashboard.html"
}
(DATA / "stage_2_6_dashboard_summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")

page = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Дашборд · Банковские и биржевые данные</title>
<style>
:root{{font-family:Arial,sans-serif;color:#1f2937;background:#f3f6f9}} body{{margin:0}} header{{background:#16334d;color:white;padding:24px 4vw}} h1{{margin:0 0 8px;font-size:26px}} header p{{margin:0;color:#dce7ef}} main{{max-width:1450px;margin:20px auto;padding:0 18px}} .cards{{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:12px;margin:14px 0}} .card,.panel{{background:white;border-radius:10px;box-shadow:0 2px 9px #132f4612;padding:14px 18px}} .card strong{{display:block;font-size:23px;margin-top:6px;color:#16334d}} .controls{{display:flex;flex-wrap:wrap;gap:14px;align-items:end}} label{{display:block;font-size:13px;font-weight:600;margin-bottom:5px}} select,input{{padding:8px 10px;border:1px solid #b8c5ce;border-radius:6px;background:white;font-size:14px}} .grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:14px 0}} .panel h2{{font-size:17px;margin:4px 0 0}} .note{{font-size:13px;color:#526170;line-height:1.5;margin:8px 0}} .verdict{{border-left:4px solid #ca7a31;padding:10px 14px;background:#fff8ee;border-radius:4px;margin:14px 0;line-height:1.5}} .full{{grid-column:1/-1}} .foot{{font-size:12px;color:#596875;padding:10px 2px 24px}} @media(max-width:850px){{.grid{{grid-template-columns:1fr}}.cards{{grid-template-columns:repeat(2,1fr)}}}}
</style></head>
<body><header><h1>Исследование банковских и биржевых данных</h1><p>Интерактивный обзор результатов анализа · общие месяцы {html.escape(start_month)} — {html.escape(end_month)}</p></header>
<main>
<div class="cards"><div class="card">Операции за выбранный период<strong id="card-ops">—</strong></div><div class="card">Общие месяцы источников<strong>{len(monthly)}</strong></div><div class="card">Флаги Isolation Forest<strong id="card-flags">—</strong></div><div class="card">Значимые связи после Holm<strong>{int(tests["significant_after_holm_005"].astype(bool).sum())} из {len(tests)}</strong></div></div>
<div class="panel controls"><p class="note">В полном периоде теста показаны 1 963 операции и 46 флагов IF. При выборе короткого периода карточки и графики пересчитываются; флаги вне выбранных месяцев не отображаются.</p><div><label for="start-month">Начало периода</label><input id="start-month" type="month" value="{html.escape(start_month)}" min="{html.escape(start_month)}" max="{html.escape(end_month)}"></div><div><label for="end-month">Конец периода</label><input id="end-month" type="month" value="{html.escape(end_month)}" min="{html.escape(start_month)}" max="{html.escape(end_month)}"></div><div><label for="metric-select">Показатель банковской активности</label><select id="metric-select"><option value="bank_count">Число операций</option><option value="amount_abs_mean" selected>Средняя абсолютная сумма</option><option value="amount_abs_sum">Сумма абсолютных операций</option></select></div><div><label for="breakdown-select">Категориальный разрез</label><select id="breakdown-select"><option>Категория</option><option>Тип операции</option></select></div></div>
<div class="verdict"><b>Результат проверки H2:</b> на 23 полных месяцах (январь 2021 — ноябрь 2022) после поправки Holm значимых связей не обнаружено. Декабрь неполный и исключён из теста. Текущие графики помогают увидеть структуру и направления связей, но не дают оснований утверждать причинность. Срабатывания Isolation Forest — кандидаты на проверку, а не подтверждённое мошенничество.</div>
<div class="grid"><section class="panel"><h2>Банковская активность</h2><p class="note"><b>Что показывает.</b> Столбцы — число операций за месяц (левая шкала), линия — средняя абсолютная сумма операции (правая шкала). <b>Зачем.</b> Так можно отдельно увидеть изменение активности и типичного размера операции. <b>Как читать.</b> Сравнивайте столбцы со столбцами, линию с линией: шкалы разные. Среднее рассчитано по модулю суммы, поэтому направление платежа не учитывается. Рост показателя сам по себе не доказывает аномалию.</p>{html_figures[0]}</section>
<section class="panel"><h2>Категория или тип операции</h2><p class="note"><b>Что показывает.</b> Для каждой категории или типа операции сопоставлены общее число операций и число записей, отмеченных Isolation Forest. <b>Зачем.</b> График помогает увидеть, в каких группах сосредоточены кандидаты на проверку. <b>Как читать.</b> Переключатель меняет категорию на тип операции; показаны до 15 наиболее частых групп. Это абсолютные количества, а не доля флагов: большие группы могут иметь больше флагов просто из-за своего размера. Флаг не означает мошенничество.</p>{html_figures[1]}</section>
<section class="panel"><h2>Валютный рынок и банковская активность</h2><p class="note"><b>Что показывает.</b> Точка соответствует месяцу и одной паре Binance; по горизонтали — разброс дневной доходности внутри месяца (волатильность), по вертикали — выбранный банковский показатель. Цвет и легенда разделяют BTC, ETH и BNB. <b>Зачем.</b> Диаграмма даёт визуальную проверку возможной совместной динамики рынка и банка. <b>Как читать.</b> Наведите курсор, чтобы увидеть месяц и значения; селектор меняет банковский показатель. Группировка точек не доказывает влияния рынка на операции.</p>{html_figures[2]}</section>
<section class="panel"><h2>Финансовые новости и банковская активность</h2><p class="note"><b>Что показывает.</b> Каждая точка — календарный месяц: по горизонтали число финансовых статей, по вертикали выбранный банковский показатель. <b>Зачем.</b> Это наглядное сопоставление объёма новостей и банковской активности. <b>Как читать.</b> Ищите общий наклон или отдельные месяцы, отличающиеся от остальных; наведите курсор для даты и значений. Точек мало (24 месяца), а график показывает совпадение изменений, не причинность. Для H2 декабрь исключён как неполный месяц.</p>{html_figures[3]}</section>
<section class="panel"><h2>Корреляции для H2</h2><p class="note"><b>Что показывает.</b> В строках — четыре внешних фактора, в столбцах — три банковских показателя; каждая из 12 ячеек содержит коэффициент ранговой связи Спирмена. <b>Как читать.</b> Число и цвет показывают направление и силу связи (от −1 до +1); наведите курсор, чтобы увидеть p-значение после поправки Холма. Звёздочка означала бы скорректированное p &lt; 0,05. <b>Результат.</b> Значимых связей 0 из 12; наибольшая по модулю ρ=0,336 для волатильности BNB и средней абсолютной суммы, p Холма=1,000. Тест выполнен на 23 полных месяцах; связь не означает причинность.</p>{html_figures[4]}</section>
<section class="panel"><h2>Контекст раскрытий SEC</h2><p class="note"><b>Что показывает.</b> Каждая точка — дата подачи отчёта JPMorgan Chase в SEC; положение по вертикали обозначает форму 10-Q или 10-K. При наведении доступны отчётный период и значения активов, обязательств и чистой прибыли. <b>Зачем.</b> Шкала показывает, когда и какие XML-раскрытия стали доступны; поэтому период отчёта и дата публикации различаются. <b>Ограничение.</b> JPMorgan не связан с владельцем анонимизированного счёта, поэтому график служит примером использования SEC XML и не проверяет H2.</p>{html_figures[5]}</section></div>
<div class="foot">Источники и определения полей описаны в docs/2_2_sources.md и docs/2_3_data_preparation.md. Все графики построены по локальным подготовленным данным проекта.</div>
</main>
<script>
const D = {json_text};
const metricLabel = D.metrics;
const start = document.getElementById('start-month'), end = document.getElementById('end-month');
const metric = document.getElementById('metric-select'), breakdownSelect = document.getElementById('breakdown-select');
const inRange = value => value >= start.value && value <= end.value;
const selectedMonths = D.months.filter(r => inRange(r.month_key));
function updateCards() {{
 const tx = D.transactions.filter(r => inRange(r.month_key));
 document.getElementById('card-ops').textContent = tx.length.toLocaleString('ru-RU');
 document.getElementById('card-flags').textContent = tx.filter(r => r.isolation_forest_flag).length.toLocaleString('ru-RU');
}}
function updateBankChart() {{
 const rows = D.months.filter(r => inRange(r.month_key));
 Plotly.restyle('bank-chart', {{x:[rows.map(r=>r.month_key)], y:[rows.map(r=>r.bank_count)]}}, [0]);
 Plotly.restyle('bank-chart', {{x:[rows.map(r=>r.month_key)], y:[rows.map(r=>r.amount_abs_mean)]}}, [1]);
}}
function updateBreakdown() {{
 const key = breakdownSelect.value;
 const rows = D.transactions.filter(r => inRange(r.month_key));
 const counts = new Map();
 rows.forEach(r => {{const label=r[key === 'Категория' ? 'category_view' : 'type_view']; if(!counts.has(label)) counts.set(label,{{n:0,f:0}}); const v=counts.get(label);v.n+=1;if(r.isolation_forest_flag)v.f+=1;}});
 const sorted=[...counts.entries()].sort((a,b)=>b[1].n-a[1].n).slice(0,15);
 const labels=sorted.map(x=>x[0]), all=sorted.map(x=>x[1].n), flagged=sorted.map(x=>x[1].f);
 Plotly.restyle('breakdown-chart', {{x:[labels],y:[all]}}, [0]);
 Plotly.restyle('breakdown-chart', {{x:[labels],y:[flagged]}}, [1]);
 Plotly.relayout('breakdown-chart', {{'title.text':`2. Разрез: ${{key.toLowerCase()}} · ${{start.value}} — ${{end.value}}`,'xaxis.title.text':key}});
}}
function updateRelations() {{
 const key=metric.value;
 for(let i=0;i<3;i++) {{
  const symbol=Object.keys(D.market).sort()[i];
  const rows=D.market[symbol].filter(r=>inRange(r.month_key));
  Plotly.restyle('market-chart', {{x:[rows.map(r=>r.volatility)],y:[rows.map(r=>r[key])],customdata:[rows.map(r=>[r.month_key,r.bank_count,r.amount_abs_sum])]}}, [i]);
 }}
 const rows=D.months.filter(r=>inRange(r.month_key));
 Plotly.restyle('news-chart', {{x:[rows.map(r=>r.news_count)],y:[rows.map(r=>r[key])],customdata:[rows.map(r=>r.month_key)]}}, [0]);
 Plotly.relayout('market-chart', {{'yaxis.title.text':metricLabel[key], 'title.text':`3. Волатильность Binance и ${{metricLabel[key].toLowerCase()}}`}});
 Plotly.relayout('news-chart', {{'yaxis.title.text':metricLabel[key], 'title.text':`4. Число новостей и ${{metricLabel[key].toLowerCase()}}`}});
}}
function updateSEC() {{
 const forms=['10-Q','10-K'];
 forms.forEach((form,i)=>{{const rows=D.sec.filter(r=>r.form===form && r.filed_date.slice(0,7)>=start.value && r.filed_date.slice(0,7)<=end.value);Plotly.restyle('sec-chart',{{x:[rows.map(r=>r.filed_date)],y:[rows.map(r=>form)]}},[i]);}});
}}
function updateAll() {{
 if(start.value>end.value) return;
 updateCards();updateBankChart();updateBreakdown();updateRelations();updateSEC();
}}
[start,end].forEach(el=>el.addEventListener('change',updateAll));
metric.addEventListener('change',updateRelations); breakdownSelect.addEventListener('change',updateBreakdown);
updateAll();
</script></body></html>'''
page = "\n".join(line.rstrip() for line in page.splitlines()) + "\n"
(REPORTS / "2_6_interactive_dashboard.html").write_text(page, encoding="utf-8")
print("Интерактивный дашборд создан:", REPORTS / "2_6_interactive_dashboard.html")
print(json.dumps(summary, ensure_ascii=False, indent=2))
