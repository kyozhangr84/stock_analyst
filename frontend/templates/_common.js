/**
 * 客户端缓存 + API工具
 * 所有页面通过 <script src="/_common.js"> 引入
 *
 * 缓存策略（sessionStorage + TTL）：
 *   - 页面跳转不丢缓存（同session共享）
 *   - 首次加载快：命中缓存 <50ms，背景异步刷新
 *   - TTL按数据新鲜度设定
 */

const TTL = {
  portfolio:    60,      // 持仓数据1分钟（变化频繁）
  hotSectors:   3600,    // 板块数据1小时
  sectorReport: 3600,
  limitUp:      1800,    // 涨停板30分钟
  recommend:    7200,    // 推荐2小时
  stockDetail:  900,     // 单股15分钟
  watchlist:    300,     // 关注列表5分钟
};

const ClientCache = {
  get(key) {
    try {
      const item = sessionStorage.getItem(`sas_${key}`);
      if (!item) return null;
      const {data, expireAt} = JSON.parse(item);
      if (Date.now() > expireAt) { sessionStorage.removeItem(`sas_${key}`); return null; }
      return data;
    } catch { return null; }
  },
  set(key, data, ttlSec) {
    try {
      sessionStorage.setItem(`sas_${key}`, JSON.stringify({
        data, expireAt: Date.now() + ttlSec * 1000
      }));
    } catch (e) {
      // storage full: clear old entries
      sessionStorage.clear();
    }
  },
  del(key) { sessionStorage.removeItem(`sas_${key}`); },
  clear() {
    Object.keys(sessionStorage).filter(k => k.startsWith('sas_')).forEach(k => sessionStorage.removeItem(k));
  }
};

/**
 * 带缓存的fetch。
 * stale-while-revalidate: 有缓存时立即返回，同时后台更新（不阻塞渲染）。
 */
async function cachedFetch(url, cacheKey, ttlSec, {swr = true} = {}) {
  const cached = ClientCache.get(cacheKey);
  if (cached) {
    if (swr) {
      // 后台悄悄刷新，不阻塞当前渲染
      fetch(url).then(r => r.json()).then(d => ClientCache.set(cacheKey, d, ttlSec)).catch(() => {});
    }
    return {...cached, _fromCache: true};
  }
  const data = await fetch(url).then(r => r.json());
  ClientCache.set(cacheKey, data, ttlSec);
  return data;
}

/** 骨架屏占位HTML */
function skeleton(lines = 3, width = '100%') {
  return Array.from({length: lines}, (_, i) =>
    `<div style="height:16px;background:linear-gradient(90deg,#1f2937 25%,#374151 50%,#1f2937 75%);background-size:200% 100%;animation:shimmer 1.5s infinite;border-radius:4px;margin-bottom:10px;width:${i===lines-1?'60%':width}"></div>`
  ).join('') + '<style>@keyframes shimmer{0%{background-position:200% 0}100%{background-position:-200% 0}}</style>';
}

/** 格式化：涨跌幅 */
function fmtPct(v, withSign = true) {
  if (v == null || isNaN(v)) return '-';
  const n = parseFloat(v);
  const cls = n > 0 ? 'up' : n < 0 ? 'down' : 'neutral';
  const s = `${withSign && n > 0 ? '+' : ''}${n.toFixed(2)}%`;
  return `<span class="${cls}">${s}</span>`;
}

/** 格式化：金额（万） */
function fmtWan(v) {
  const n = parseFloat(v);
  if (isNaN(n)) return '-';
  return `¥${(n / 10000).toFixed(1)}万`;
}

/** 跳转详情页 */
function goDetail(symbol, name = '') {
  window.location = `/stock/${symbol}?name=${encodeURIComponent(name)}`;
}
