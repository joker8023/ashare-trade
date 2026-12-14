#!/usr/bin/env node
/**
 * A股尾盘选股 —— 六步漏斗 + 评分取前 N（默认 4）+ 实时买入价落盘
 *
 * 用法（项目根目录）:
 *   node .dsh/skills/ashare-six-step-screen/scripts/pick4.mjs
 *   node .dsh/skills/ashare-six-step-screen/scripts/pick4.mjs --n 4 --pct 3 5 --cap 200 --vr 1 --turn 5 10 --days 4
 *
 * 行为:
 *   1. 判断是否交易日（周末 / 指数当日无K线 => 非交易日，输出 {"ok":false,"skip":true} 退出）
 *   2. 跑六步漏斗（涨幅→剔ST→市值→量比→换手→涨停记忆→分时三信号）
 *   3. 对通过 ② 的候选打分，按 A/B/C + 分数排序取前 N 只
 *   4. 批量抓最新价作为买入价
 *   5. 写入 state/picks/<北京日期>.json（供次日结算）
 *
 * stdout 只输出一个 JSON；进度与告警走 stderr。
 */
import fs from "node:fs/promises";
import path from "node:path";

const ROOT = process.cwd();

// ---------- 参数 ----------
const argv = process.argv.slice(2);
const opt = { n: 4, pctLo: 3, pctHi: 5, capMax: 200, vrMin: 1, turnLo: 5, turnHi: 10, days: 4 };
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === "--n") opt.n = +argv[++i];
  else if (a === "--pct") { opt.pctLo = +argv[++i]; opt.pctHi = +argv[++i]; }
  else if (a === "--cap") opt.capMax = +argv[++i];
  else if (a === "--vr") opt.vrMin = +argv[++i];
  else if (a === "--turn") { opt.turnLo = +argv[++i]; opt.turnHi = +argv[++i]; }
  else if (a === "--days") opt.days = +argv[++i];
}

const log = (...a) => process.stderr.write(a.join(" ") + "\n");

const UA = {
  "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  "Referer": "https://quote.eastmoney.com/",
};

async function jget(url, tries = 6) {
  let last;
  for (let i = 0; i < tries; i++) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 15000);
      const res = await fetch(url, { headers: UA, signal: ctrl.signal });
      clearTimeout(timer);
      if (!res.ok) throw new Error("HTTP " + res.status);
      return await res.json();
    } catch (e) {
      last = e;
      await new Promise((r) => setTimeout(r, 300 + 250 * i));
    }
  }
  throw new Error("请求失败 " + last.message + " :: " + url.slice(0, 120));
}

async function pool(items, n, fn) {
  const out = new Array(items.length);
  let idx = 0;
  await Promise.all(
    Array.from({ length: Math.min(n, items.length) }, async () => {
      while (true) {
        const i = idx++;
        if (i >= items.length) return;
        try { out[i] = await fn(items[i], i); }
        catch (e) { out[i] = { __error: e.message, code: items[i].f12 }; }
      }
    })
  );
  return out;
}

// ---------- 板块规则 ----------
function limitPctOf(code, name) {
  const isST = /ST/i.test(name || "");
  if (/^(688|689)/.test(code)) return 0.20;
  if (/^(300|301|302)/.test(code)) return 0.20;
  if (/^(8|4|920)/.test(code)) return 0.30;
  return isST ? 0.05 : 0.10;
}
const secidOf = (code) => (/^(6|9|688|689)/.test(code) ? "1." : "0.") + code;
const round2 = (x) => Math.round(x * 100) / 100;

// ---------- 北京日期/时间 ----------
function bjParts(d = new Date()) {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }).formatToParts(d).reduce((a, p) => (a[p.type] = p.value, a), {});
}
const bj = bjParts();
const TODAY = bj.year + "-" + bj.month + "-" + bj.day;
const HHMM = bj.hour + ":" + bj.minute;

// ---------- 交易日判断 ----------
async function indexBars(lmt = 3) {
  const d = await jget("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000001&klt=101&fqt=0&end=20500101&lmt=" + lmt +
    "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61");
  return (d?.data?.klines || []).map((l) => {
    const p = l.split(",");
    return { date: p[0], close: +p[2], pct: +p[8] };
  });
}

async function tradingDayCheck() {
  const wd = new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Shanghai", weekday: "short" }).format(new Date());
  if (wd === "Sat" || wd === "Sun") return { ok: false, reason: "周末休市", today: TODAY };
  let bars = [];
  try { bars = await indexBars(3); } catch (e) { return { ok: true, warn: "指数K线获取失败，无法二次校验交易日: " + e.message }; }
  const last = bars[bars.length - 1]?.date;
  if (last !== TODAY) return { ok: false, reason: "指数当日无K线（休市），最新 " + (last || "无"), today: TODAY };
  return { ok: true };
}

// ---------- 市场环境 ----------
const INDEXES = [["上证指数", "1.000001"], ["深证成指", "0.399001"], ["创业板指", "0.399006"], ["科创50", "1.000688"], ["北证50", "0.899050"]];

async function marketRegime() {
  const idx = [];
  for (const [n, s] of INDEXES) {
    try {
      const d = await jget("https://push2.eastmoney.com/api/qt/stock/get?secid=" + s + "&fields=f43,f60,f170");
      if (d?.data) idx.push({ name: n, pct: +(d.data.f170 / 100).toFixed(2) });
    } catch { /* 指数缺失不阻断 */ }
  }
  const hot = idx.reduce((a, b) => (b.pct > (a?.pct ?? -99) ? b : a), null);
  return { indexes: idx, extreme: hot && hot.pct >= 5 ? hot.name + " " + (hot.pct >= 0 ? "+" : "") + hot.pct + "%" : null };
}

// ---------- 全市场 ----------
const FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048";

async function fetchUniverse() {
  const seen = new Map();
  let pageFail = 0;
  const floor = opt.pctLo - 0.6;
  for (let pn = 1; pn <= 90; pn++) {
    let d;
    try {
      d = await jget("https://push2.eastmoney.com/api/qt/clist/get?pn=" + pn + "&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs=" + encodeURIComponent(FS) +
        "&fields=f2,f3,f8,f10,f12,f14,f20,f21,f62,f100");
    } catch { if (++pageFail > 3) break; continue; }
    const diff = d?.data?.diff;
    if (!diff || !diff.length) break;
    let added = 0;
    for (const s of diff) if (s?.f12 && !seen.has(s.f12)) { seen.set(s.f12, s); added++; }
    const minPct = Math.min(...diff.map((s) => (typeof s.f3 === "number" ? s.f3 : 999)));
    if (diff.length < 100 || minPct < floor || (added === 0 && pn > 2)) break;
  }
  return [...seen.values()];
}

// ---------- 个股 ----------
async function kline(code) {
  const d = await jget("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=" + secidOf(code) +
    "&klt=101&fqt=0&end=20500101&lmt=" + (opt.days + 8) +
    "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61");
  return (d?.data?.klines || []).map((l) => {
    const p = l.split(",");
    return { date: p[0], open: +p[1], close: +p[2], high: +p[3], low: +p[4], pct: +p[8] };
  });
}

function limitMemory(bars, code, name) {
  const lim = limitPctOf(code, name);
  const hist = bars.slice(0, -1);
  const recent = hist.slice(-opt.days);
  const hits = [];
  recent.forEach((b, i) => {
    const prev = hist[hist.length - recent.length - 1 + i];
    if (!prev) return;
    const up = round2(prev.close * (1 + lim));
    if (b.high >= up - 0.005) hits.push({ date: b.date, zt: b.close >= up - 0.005, pct: b.pct });
  });
  return { lim, hits };
}

async function trends(code) {
  const d = await jget("https://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=" + secidOf(code) +
    "&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13&fields2=f51,f52,f53,f54,f55,f56,f57,f58&iscr=0&ndays=1");
  return {
    pre: d?.data?.preClose,
    tr: (d?.data?.trends || []).map((l) => {
      const p = l.split(",");
      return { t: p[0].slice(11, 16), price: +p[2], high: +p[3], low: +p[4], avg: +p[7] };
    }).filter((x) => x.price > 0),
  };
}

function intradaySignals(tr) {
  if (tr.length < 60) {
    const below = tr.filter((b) => b.price < b.avg);
    const last = tr[tr.length - 1];
    const vsAvg = +((last.price - last.avg) / last.avg * 100).toFixed(2);
    return {
      ok: false, near: false,
      fails: ["⑥ 分时仅 " + tr.length + " 根（至 " + last.t + "），尾盘三信号无法评估"],
      aboveAll: below.length === 0,
      openOnly: below.length === 0 || below[below.length - 1].t <= "10:00",
      tailNewHigh: false, vsAvg, tailGap: null, last,
    };
  }
  const below = tr.filter((b) => b.price < b.avg);
  const lastBelow = below.length ? below[below.length - 1].t : null;
  const aboveAll = below.length === 0;
  const openOnly = lastBelow === null || lastBelow <= "10:00";

  const head = tr.filter((b) => b.t < "14:30");
  const tail = tr.filter((b) => b.t >= "14:30");
  const hiAll = Math.max(...tr.map((b) => b.high));
  const hiHead = head.length ? Math.max(...head.map((b) => b.high)) : 0;
  const last = tr[tr.length - 1];
  const vsAvg = +((last.price - last.avg) / last.avg * 100).toFixed(2);

  if (!tail.length) {
    return {
      ok: false, near: false,
      fails: ["⑥ 无 14:30 后数据（当前 " + last.t + "，尾盘三信号无法评估）"],
      aboveAll, openOnly, tailNewHigh: false, vsAvg, tailGap: null, last,
    };
  }
  const hiTail = Math.max(...tail.map((b) => b.high));
  const hiTailT = tail.find((b) => b.high === hiTail).t;
  const tailNewHigh = hiTail > hiHead + 1e-9;
  const tailGap = +((hiTail - hiAll) / hiAll * 100).toFixed(2);
  const after = tr.slice(tr.findIndex((b) => b.t === hiTailT) + 1);
  const lowAfter = after.length ? after.reduce((a, b) => (b.low < a.low ? b : a)) : null;
  const pullback = lowAfter ? (hiTail - lowAfter.low) / hiTail : 0;
  const brokeAvg = lowAfter ? lowAfter.low < lowAfter.avg : false;
  const gapToAvg = lowAfter ? +((lowAfter.low - lowAfter.avg) / lowAfter.avg * 100).toFixed(2) : null;
  const hasPullback = pullback >= 0.0015 && after.length >= 3;
  const holdsAvg = !brokeAvg;

  const fails = [];
  if (!aboveAll) fails.push("① 全天有 " + (below.length / tr.length * 100).toFixed(1) + "% 时间在均价线下方（末次 " + lastBelow + "）");
  if (!tailNewHigh) fails.push("② 日高 " + hiAll.toFixed(2) + "，14:30 后最高 " + hiTail.toFixed(2) + "@" + hiTailT + "，" + (tailGap === 0 ? "仅回抽未突破" : "差 " + tailGap.toFixed(2) + "%"));
  const canCheck3 = tailNewHigh && after.length >= 3;
  if (canCheck3 && !hasPullback) fails.push("③ 新高后无明显回踩（仅 " + (pullback * 100).toFixed(2) + "%）");
  if (canCheck3 && !holdsAvg) fails.push("③ 新高后回踩跌破均价线（" + gapToAvg + "%）");

  const near = (!aboveAll && openOnly) || (!tailNewHigh && tailGap >= -1.0) || (canCheck3 && (!hasPullback || !holdsAvg) && gapToAvg !== null && gapToAvg >= -0.3);

  return {
    ok: fails.length === 0, near, fails,
    aboveAll, openOnly, tailNewHigh, tailGap: tailGap === null ? null : +tailGap.toFixed(2),
    hiTail, hiTailT, pullback: +(pullback * 100).toFixed(2), vsAvg, last,
  };
}

// ---------- 评分 ----------
function scoreOf(r) {
  const mem = Math.min(40, r.ztCount * 12 + r.hits.length * 2);
  const vr = Math.min(20, r.volRatio * 6);
  const turn = Math.max(0, 15 * (1 - Math.abs(r.turnover - 7.5) / 2.5));
  const pct = Math.max(0, 10 * (1 - Math.abs(r.pct - 4.2) / 1.2));
  let sig = 0;
  if (r.sig.ok) sig = 15;
  else if (r.sig.near && r.sig.fails.length <= 1) sig = 10;
  else if (r.sig.fails.length === 1) sig = 7;
  else if (r.sig.fails.length === 2) sig = 3;
  sig += Math.min(4, Math.max(0, (r.sig.vsAvg || 0) * 2));
  return +(mem + vr + turn + pct + sig).toFixed(1);
}

function reasonOf(r) {
  const bits = ["近" + r.hits.length + "日有" + (r.ztCount > 0 ? "封板" : "触板")];
  if (r.sig.openOnly && !r.sig.aboveAll) bits.push("开盘后即站回均价线");
  else if (r.sig.aboveAll) bits.push("全天站在均价线上");
  bits.push("量比" + r.volRatio);
  bits.push("距均价" + (r.sig.vsAvg >= 0 ? "+" : "") + r.sig.vsAvg + "%");
  if (r.sig.tailNewHigh) bits.push("尾盘创新高");
  return bits.join("，");
}

// ---------- 主流程 ----------
const gate = await tradingDayCheck();
if (!gate.ok) {
  const out = { ok: false, skip: true, date: TODAY, time: HHMM, reason: gate.reason };
  log("[skip] " + gate.reason);
  process.stdout.write(JSON.stringify(out));
  process.exit(0);
}

const universe = await fetchUniverse();
const valid = universe.filter((s) => typeof s.f3 === "number" && typeof s.f2 === "number" && s.f2 > 0);

const F = {};
F["抓取样本(涨幅≥" + (opt.pctLo - 0.6).toFixed(1) + "%)"] = valid.length;
const band = valid.filter((s) => s.f3 >= opt.pctLo && s.f3 <= opt.pctHi);
F["①涨幅 " + opt.pctLo + "-" + opt.pctHi + "%"] = band.length;
const nb = band.filter((s) => !/ST|退/i.test(s.f14 || ""));
F["剔除ST/退市"] = nb.length;
const cap = nb.filter((s) => (s.f20 || 0) < opt.capMax * 1e8);
F["③总市值<" + opt.capMax + "亿"] = cap.length;
const vrf = cap.filter((s) => Number(s.f10) > opt.vrMin);
F["④量比>" + opt.vrMin] = vrf.length;
const tof = vrf.filter((s) => s.f8 >= opt.turnLo && s.f8 <= opt.turnHi);
F["⑤换手 " + opt.turnLo + "-" + opt.turnHi + "%"] = tof.length;

log("[funnel] " + JSON.stringify(F));

const evaluated = await pool(tof, 6, async (s) => {
  const bars = await kline(s.f12);
  const mem = limitMemory(bars, s.f12, s.f14);
  if (!mem.hits.length) return { code: s.f12, skip: true };
  const { pre, tr } = await trends(s.f12);
  const sig = intradaySignals(tr);
  return {
    code: s.f12, name: s.f14, industry: s.f100,
    pct: s.f3, price: s.f2, turnover: s.f8, volRatio: Number(s.f10),
    capYi: +(s.f20 / 1e8).toFixed(1), floatCapYi: +(s.f21 / 1e8).toFixed(1),
    mainInflowWan: Math.round((s.f62 || 0) / 1e4),
    limitPct: mem.lim * 100,
    hits: mem.hits.map((h) => h.date.slice(5) + (h.zt ? "封板" : "触板") + " " + h.pct.toFixed(2) + "%"),
    ztCount: mem.hits.filter((h) => h.zt).length,
    pre, sig,
  };
});

const cands = evaluated.filter((r) => r && !r.__error && !r.skip);
F["②近 " + opt.days + " 日涨停记忆"] = cands.length;
F["⑥分时三信号全中"] = cands.filter((r) => r.sig.ok).length;

const tierOf = (r) => (r.sig.ok ? "A" : r.sig.near && r.sig.fails.length === 1 ? "B" : "C");
for (const r of cands) { r.tier = tierOf(r); r.score = scoreOf(r); r.reason = reasonOf(r); }
cands.sort((a, b) => "ABC".indexOf(a.tier) - "ABC".indexOf(b.tier) || b.score - a.score || b.ztCount - a.ztCount);

const picks = cands.slice(0, opt.n);

// 批量抓最新价作为买入价
if (picks.length) {
  try {
    const secids = picks.map((p) => secidOf(p.code)).join(",");
    const d = await jget("https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&secids=" + secids + "&fields=f2,f3,f12,f14");
    const arr = d?.data?.diff || [];
    const m = new Map(arr.map((s) => [s.f12, s]));
    for (const p of picks) {
      const q = m.get(p.code);
      if (q && typeof q.f2 === "number" && q.f2 > 0) {
        p.buyPrice = q.f2;
        p.buyPct = typeof q.f3 === "number" ? q.f3 : p.pct;
      }
    }
    log("[quote] 实时价已刷新 " + picks.filter((p) => p.buyPrice).length + "/" + picks.length);
  } catch (e) {
    log("[quote] 实时价刷新失败，回退漏斗价: " + e.message);
    for (const p of picks) { p.buyPrice = p.price; p.buyPct = p.pct; }
  }
}

const regime = await marketRegime();

const tierCount = picks.reduce((a, p) => (a[p.tier] = (a[p.tier] || 0) + 1, a), {});
const hasBC = picks.some((p) => p.tier !== "A");
const shortfall = picks.length < opt.n
  ? (cands.length === 0 ? "六步漏斗无候选" : "候选仅 " + cands.length + " 只，不足 " + opt.n + " 只")
  : null;
const tierNote = !picks.length
  ? "无候选"
  : hasBC ? "含 " + Object.keys(tierCount).filter((k) => k !== "A").join("/") + " 级（A 级不足 " + opt.n + " 只）" : "全部 A 级";

const result = {
  ok: true,
  date: TODAY,
  time: HHMM,
  funnel: F,
  regime,
  params: opt,
  picks: picks.map((p) => ({
    code: p.code, name: p.name, tier: p.tier, score: p.score,
    buyPrice: p.buyPrice, buyPct: p.buyPct,
    turnover: p.turnover, volRatio: p.volRatio, capYi: p.capYi,
    industry: p.industry, hits: p.hits, ztCount: p.ztCount,
    sig: { aboveAll: p.sig.aboveAll, openOnly: p.sig.openOnly, tailNewHigh: p.sig.tailNewHigh, vsAvg: p.sig.vsAvg, tailGap: p.sig.tailGap },
    reason: p.reason,
  })),
  tierCount,
  shortfall,
  tierNote,
};

await fs.mkdir(path.join(ROOT, "state", "picks"), { recursive: true });
const outPath = path.join(ROOT, "state", "picks", TODAY + ".json");
await fs.writeFile(outPath, JSON.stringify(result, null, 2));
log("[write] " + path.relative(ROOT, outPath));

process.stdout.write(JSON.stringify(result));
