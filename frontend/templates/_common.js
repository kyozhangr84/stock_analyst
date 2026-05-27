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
    return {...cached, _cached: true};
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
  navTo(`/stock/${symbol}?name=${encodeURIComponent(name)}`);
}

// ─── 统一导航栏 ──────────────────────────────────────────────

const NAV_LINKS = [
  { path: '/',          label: '今日',     icon: '🏠' },
  { path: '/watchlist', label: '⭐ 关注',  icon: '' },
  { path: '/recommend', label: '推荐',     icon: '🎯' },
  { path: '/report',    label: '板块',     icon: '📊' },
  { path: '/positions', label: '仓位',     icon: '💼' },
  { path: '/tracker',   label: '追踪',     icon: '📈' },
  { path: '/backtest',  label: '回测',     icon: '🔬' },
  { path: '/guide',     label: '手册',     icon: '📖', dim: true },
];

/**
 * 立即加载反馈 — 点击nav链接时调用，用户感觉"立即响应"。
 * 实际是原生链接跳转，但通过视觉反馈消除"无响应"感。
 */
function navTo(url) {
  // 顶部蓝色进度条
  const bar = document.getElementById('_nav_loading_bar');
  if (bar) bar.style.width = '70%';
  window.location.href = url;
}

/**
 * 初始化/修复导航栏。
 * 在每个页面 <script> 最顶部调用，或 DOMContentLoaded 后调用。
 * 作用：
 *  1. 强制 sticky + z-index（修复位移问题）
 *  2. 统一 nav 内容（所有页面完全一致）
 *  3. 自动高亮当前页
 *  4. 点击立即显示加载条
 */
function initNav() {
  // 注入全局样式（只注入一次）
  if (!document.getElementById('_nav_styles')) {
    const style = document.createElement('style');
    style.id = '_nav_styles';
    style.textContent = `
      /* 全局loading条 */
      #_nav_loading_bar {
        position: fixed; top: 0; left: 0; height: 3px; width: 0%;
        background: linear-gradient(90deg, #2563eb, #60a5fa);
        z-index: 9999; transition: width .3s ease;
        pointer-events: none;
      }
      /* Nav固顶 */
      nav.nav, .nav {
        position: sticky !important;
        top: 0 !important;
        z-index: 500 !important;
        background: #111827 !important;
        border-bottom: 1px solid #1f2937 !important;
        flex-wrap: wrap !important;
        overflow: hidden !important;
        height: auto !important;
        min-height: 52px !important;
      }
      @media (max-width: 900px) {
        nav.nav, .nav { padding: 4px 12px !important; gap: 1px !important; }
        nav.nav a, .nav a { font-size: 12px !important; padding: 4px 7px !important; }
        .nav-brand { font-size: 14px !important; margin-right: 4px !important; }
        .market-badge-nav { display: none !important; }
      }
      /* 点击态 */
      .nav a:active { background: #2563eb !important; color: white !important; }
      /* 当前页高亮 */
      .nav a._active {
        background: #1e3a5f !important;
        color: #93c5fd !important;
        font-weight: 600;
      }
    `;
    document.head.appendChild(style);
  }

  // 注入全局 loading bar（如果不存在）
  if (!document.getElementById('_nav_loading_bar')) {
    const bar = document.createElement('div');
    bar.id = '_nav_loading_bar';
    document.body.prepend(bar);
  }

  // 找到 nav 元素并重建内容
  const nav = document.querySelector('nav.nav, nav[class*="nav"]');
  if (!nav) return;

  const currentPath = window.location.pathname;

  // 生成一致的 nav HTML
  const linksHtml = NAV_LINKS.map(l => {
    const isActive = (l.path === '/' ? currentPath === '/' : currentPath.startsWith(l.path));
    const activeClass = isActive ? ' _active' : '';
    const dimStyle = l.dim ? 'opacity:.6' : '';
    return `<a href="${l.path}" class="nav-link${activeClass}" style="${dimStyle}" data-path="${l.path}">${l.label}</a>`;
  }).join('\n  ');

  nav.innerHTML = `
  <span class="nav-brand" style="font-size:16px;font-weight:700;color:#60a5fa;margin-right:8px;flex-shrink:0;cursor:pointer" onclick="navTo('/')">📈 交易助手</span>
  ${linksHtml}
  `;

  // 统一样式
  Object.assign(nav.style, {
    padding: '0 20px',
    height: '52px',
    display: 'flex',
    alignItems: 'center',
    gap: '2px',
    flexWrap: 'nowrap',
    overflow: 'hidden',
  });

  // 给所有 nav 链接加点击即时反馈
  nav.querySelectorAll('a.nav-link').forEach(a => {
    a.addEventListener('click', e => {
      e.preventDefault();
      const dest = a.getAttribute('href');
      if (dest === currentPath) return; // 当前页不重载

      // 立即视觉反馈：当前active项标蓝，loading条出现
      nav.querySelectorAll('a._active').forEach(el => el.classList.remove('_active'));
      a.classList.add('_active');
      a.style.background = '#2563eb';
      a.style.color = 'white';

      const bar = document.getElementById('_nav_loading_bar');
      if (bar) { bar.style.width = '60%'; }

      // 稍后真正导航（让视觉反馈先渲染）
      setTimeout(() => { window.location.href = dest; }, 50);
    });
  });

  // 页面加载完成后收起 loading bar
  window.addEventListener('load', () => {
    const bar = document.getElementById('_nav_loading_bar');
    if (bar) {
      bar.style.width = '100%';
      setTimeout(() => { bar.style.width = '0%'; }, 300);
    }
  });
}

// 页面就绪后自动初始化
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => { initNav(); _initMarketStatus(); });
} else {
  initNav();
  _initMarketStatus();
}

// ─── 市场状态 ────────────────────────────────────────────────

let _marketStatus = null;

async function _initMarketStatus() {
  try {
    const data = await cachedFetch('/api/market-status', 'market_status', 300, {swr: false});
    _marketStatus = data;
    _renderMarketBadge(data);
  } catch(e) {}
}

function _renderMarketBadge(data) {
  const nav = document.querySelector('nav.nav, nav[class*="nav"]');
  if (!nav) return;

  // 移除已有的市场状态徽标
  const existing = nav.querySelector('.market-badge-nav');
  if (existing) existing.remove();

  const badge = document.createElement('span');
  badge.className = 'market-badge-nav';
  const color = data.is_trading ? '#34d399' : '#6b7280';
  const bg    = data.is_trading ? '#0f2018' : '#1f2937';
  badge.style.cssText = `
    margin-left: auto; font-size: 11px; padding: 3px 8px; border-radius: 10px;
    background: ${bg}; color: ${color}; white-space: nowrap; flex-shrink: 0;
    border: 1px solid ${data.is_trading ? '#14532d' : '#374151'};
  `;
  badge.title = data.price_note;
  badge.textContent = data.is_trading ? '🟢 交易中' : `⚫ ${data.status}`;
  nav.appendChild(badge);
}

/** 获取市场状态（同步，从缓存）*/
function getMarketStatus() { return _marketStatus; }

/** 自适应刷新间隔（开市30秒，休市1小时）*/
function adaptiveRefreshInterval() {
  return (_marketStatus?.update_interval_sec || 3600) * 1000;
}
