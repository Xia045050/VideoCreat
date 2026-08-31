'use strict';
/* 英语故事动画工坊 - 前端 SPA */

const $ = s => document.querySelector(s);
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

let TOKEN = localStorage.getItem('ess_token') || '';
let pollTimer = null;
let busyScenes = new Set();   // 正在生图的场景号
let queuedOps = [];           // 待生成的图片操作队列：{type:'regen'|'modify'|'add', n, photoIdx?, instruction?}
let busyWords = new Set();    // 正在生图的单词序号
let busyCreFs = new Set();    // 正在生成/重新生成角色参考图的角色 key
let busyCollect = false;      // 正在一键收集素材
const pendingVideoClicks = new Set();  // 刚提交的视频修改/重生成（等轮询状态接管）
const freshDoneVideos = new Set();     // 刚完成、用户还没点击过的视频（绿框标识）
let pageLoadMs = Date.now();           // 本次页面加载时间（用于判断"新完成"）
function seenKey(pid) { return 'vseen_' + pid; }
window.__pageLoadMs = Date.now();
function markVideoSeen(task) {
  if (!task || !state.project) return;
  try {
    const s = loadSeen(state.project.id);
    s.add(task);
    saveSeen(state.project.id, s);
  } catch (e) { /* ignore */ }
}
function loadSeen(pid) {
  try { return new Set(JSON.parse(localStorage.getItem(seenKey(pid)) || '[]')); }
  catch (e) { return new Set(); }
}
function saveSeen(pid, set) { localStorage.setItem(seenKey(pid), JSON.stringify(Array.from(set))); }
// 直接清除某个视频卡的"刚完成"绿框/角标（不重渲染，避免打断正在播放的视频）
function clearVideoFresh(box) {
  if (!box) return;
  box.querySelectorAll('.fresh-badge').forEach(b => b.remove());
  box.querySelectorAll('.fresh-frame').forEach(d => d.classList.remove('fresh-frame'));
}
let voiceFiles = [];                   // 待上传的配音文件（多选，按顺序拼接）
let busyVoice = false;                 // 配音上传/字幕生成中
function saveQueue() {
  // 待生成队列按项目持久化（刷新页面不丢）
  if (state.project) localStorage.setItem('ess_queue_' + state.project.id, JSON.stringify(queuedOps));
}
let queueRunning = false;     // 待生成列表执行中（等待项显示"等待生成中…"）
let busyPdf = false;          // 正在生成故事 PDF
let bankMap = {};             // 单词库: en_lower -> 复习记录
let confirmedImages = false;  // 用户是否已确认所有图片（重置条件：重生成/修改图片时）
let state = { project: null, videos: [], knownVideoStatus: {} };

/* ---------------- API ---------------- */
async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (TOKEN) headers['X-Auth-Token'] = TOKEN;
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  const r = await fetch(path, { method: opts.method || 'GET', headers, body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined, signal: opts.signal || undefined });
  let d = null;
  try { d = await r.json(); } catch (e) { /* ignore */ }
  if (r.status === 401) { showLogin(); throw new Error('需要访问口令'); }
  if (!r.ok || (d && d.ok === false)) throw new Error((d && d.error) || ('HTTP ' + r.status));
  return d;
}

/* ---------------- UI 工具 ---------------- */
let toastTimer = null;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

function modal(html, wide) { $('#modal-root').innerHTML = '<div class="mask"><div class="modal' + (wide ? ' wide' : '') + '">' + html + '</div></div>'; }
function closeModal() { $('#modal-root').innerHTML = ''; }

function showLoading(text) {
  const el = document.createElement('div');
  el.id = 'loading-screen';
  el.className = 'loading-screen';
  el.innerHTML = '<div class="spinner"></div><div>' + esc(text || '处理中…') + '</div>';
  document.body.appendChild(el);
}
function hideLoading() { const el = $('#loading-screen'); if (el) el.remove(); }

function setTitle(t) {
  $('#title').textContent = t;
  document.title = t;
}

/* ---------------- 登录 ---------------- */
function showLogin() {
  $('#login').classList.remove('hidden');
  $('#header').classList.add('hidden');
  $('#view').classList.add('hidden');
}
function enterApp() {
  $('#login').classList.add('hidden');
  $('#header').classList.remove('hidden');
  $('#view').classList.remove('hidden');
  route();
}

/* ---------------- 路由 ---------------- */
function route() {
  clearInterval(pollTimer);
  pollTimer = null;
  busyScenes = new Set();
  busyWords = new Set();
  busyCreFs = new Set();
  busyCollect = false;
  busyPdf = false;
  queueRunning = false;
  busyVoice = false;
  voiceFiles = [];
  const h = location.hash || '#/';
  if (h.startsWith('#/p/')) return renderProject(h.slice(4));
  if (h.startsWith('#/bank')) return renderBank();
  return renderHome();
}
window.addEventListener('hashchange', route);

/* ---------------- 首页 ---------------- */
async function renderHome() {
  setTitle('英语故事动画工坊');
  $('#btn-back').classList.add('hidden');
  $('#header-actions').innerHTML = '<button class="btn sm ghost" id="bank-btn">📚 单词库</button>';
  const v = $('#view');
  v.innerHTML = '';
  try {
    const d = await api('/api/projects');
    const projs = d.projects || [];
    let html = '<div class="new-box" id="new-btn"><div class="big">✏️</div><div>输入主题，AI 编故事（中文 → 英语）→ 出图 → 做视频</div><div class="muted" style="font-size:12px;margin-top:6px">主题想不出来？弹窗里点 🎲 随机换一个</div></div>';
    html += '<div class="section"><div class="section-title">我的故事项目</div>';
    if (!projs.length) {
      html += '<div class="empty"><span class="big">📚</span>还没有项目，点上面开始创作吧</div>';
    } else {
      for (const p of projs) {
        html += `<div class="card" data-id="${esc(p.id)}">
          <div class="card-title">${esc(p.title)}</div>
          <div class="card-sub">主题：${esc(p.theme)} · ${esc(p.created_at)}</div>
          <div class="card-meta">
            <span class="tag">🎨 ${p.image_count}/${p.scene_count} 图</span>
            <span class="tag">🎬 ${p.video_count} 视频</span>
            <span class="tag" style="margin-left:auto;background:#fdecec;color:#d9534f" data-del="${esc(p.id)}">删除</span>
          </div>
        </div>`;
      }
    }
    html += '</div>';
    v.innerHTML = html;

    $('#new-btn').addEventListener('click', openNewProject);
    $('#bank-btn').addEventListener('click', () => location.hash = '#/bank');
    for (const el of v.querySelectorAll('.card')) {
      el.addEventListener('click', e => {
        if (e.target.closest('[data-del]')) return;
        location.hash = '#/p/' + el.dataset.id;
      });
    }
    for (const el of v.querySelectorAll('[data-del]')) {
      el.addEventListener('click', e => {
        e.stopPropagation();
        const id = el.dataset.del;
        modal(`<h3>删除项目</h3><p>确定删除这个项目及其全部图片吗？视频任务不受影响。</p>
          <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
          <button class="btn danger" id="m-ok">删除</button></div>`);
        $('#m-cancel').addEventListener('click', closeModal);
        $('#m-ok').addEventListener('click', async () => {
          closeModal();
          try { await api('/api/projects/' + id, { method: 'DELETE' }); toast('已删除'); renderHome(); }
          catch (e) { toast(e.message); }
        });
      });
    }
  } catch (e) {
    v.innerHTML = `<div class="empty"><span class="big">😵</span>${esc(e.message)}</div>`;
  }
}

/* 随机主题池：新建故事时点 🎲 随机换一个 */
const THEMES = [
  '消防员灭火', '去动物园', '小鸭子学游泳', '生日派对吃蛋糕', '恐龙世界探险',
  '坐火车去旅行', '太空探险', '海边捡贝壳', '森林野餐', '逛超市买菜',
  '下雨天踩水坑', '学骑自行车', '果园摘苹果', '森林动物运动会', '开一场音乐会',
  '圣诞老人送礼物', '农场里的小动物', '海底世界探险', '认识数字', '马路上的小汽车',
  '帮妈妈做蛋糕', '公园放风筝', '认识颜色', '昆虫王国', '城堡里的小公主',
  '第一次看牙医', '坐飞机去旅游', '春天开花了', '小厨师做饭', '雨后的彩虹'
];

function randTheme() {
  const input = $('#new-theme');
  const cur = (input ? input.value : '').trim();
  const pool = THEMES.filter(t => t !== cur);
  return pool[Math.floor(Math.random() * pool.length)] || THEMES[0];
}

function fillThemeChips() {
  const el = $('#theme-chips');
  const input = $('#new-theme');
  if (!el || !input) return;
  const cur = input.value.trim();
  const arr = THEMES.filter(t => t !== cur).slice();
  const picked = [];
  while (picked.length < 8 && arr.length) {
    picked.push(arr.splice(Math.floor(Math.random() * arr.length), 1)[0]);
  }
  el.innerHTML = picked.map(t => `<span class="theme-chip" data-theme="${esc(t)}">${esc(t)}</span>`).join('');
  for (const c of el.querySelectorAll('.theme-chip')) {
    c.addEventListener('click', () => {
      input.value = c.dataset.theme;
      c.classList.add('pick');
      setTimeout(() => c.classList.remove('pick'), 400);
      input.focus();
    });
  }
}

function openNewProject() {
  modal(`<h3>✏️ 新建英语故事</h3>
    <p class="muted" style="font-size:12px;margin-bottom:12px">输入一个主题，AI 会把主角安排成可爱小动物，编一个中文谐音记忆故事，再翻成简单英语版</p>
    <div class="theme-row">
      <input id="new-theme" placeholder="例如：小鸭子学游泳" maxlength="30" autocomplete="off">
      <button class="theme-dice" id="theme-dice" title="随机换一个主题">🎲</button>
    </div>
    <p class="label">主题想不出来？点 🎲 随机，或挑一个：</p>
    <div class="theme-chips" id="theme-chips"></div>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">✨ 开始创作故事</button></div>`);
  fillThemeChips();
  $('#theme-dice').addEventListener('click', () => {
    const input = $('#new-theme');
    input.value = randTheme();
    fillThemeChips();
    const d = $('#theme-dice');
    d.classList.remove('roll');
    void d.offsetWidth; // 重新触发滚动动画
    d.classList.add('roll');
    input.focus();
    input.select();
  });
  $('#m-cancel').addEventListener('click', closeModal);
  $('#new-theme').addEventListener('keydown', e => { if (e.key === 'Enter') $('#m-ok').click(); });
  $('#m-ok').addEventListener('click', async () => {
    const theme = $('#new-theme').value.trim();
    if (!theme) { toast('请输入主题'); return; }
    closeModal();
    showLoading('AI 正在编故事…（中文 → 英语，约 60~120 秒）');
    try {
      const d = await api('/api/projects', { method: 'POST', body: { theme } });
      hideLoading();
      toast('故事完成！');
      location.hash = '#/p/' + d.project.id;
    } catch (e) {
      hideLoading();
      toast(e.message);
    }
  });
}

/* ---------------- 项目详情 ---------------- */
function fileImgUrl(proj, file, updatedAt, thumb) {
  if (!file) return '';
  let url = `/img?project=${encodeURIComponent(proj.id)}&file=${encodeURIComponent(file)}&v=${updatedAt ? encodeURIComponent(updatedAt) : ''}`;
  if (thumb) url += '&thumb=1';
  if (TOKEN) url += '&token=' + encodeURIComponent(TOKEN);
  return url;
}

// 列表/卡片展示用缩略图（640 宽 JPEG，加载快）；点击预览走 ORIGINAL 原图
function imgUrl(proj, s, full) {
  const u = fileImgUrl(proj, s.file, s.updated_at, !full);
  return u || s.img_url || '';
}

function endImgUrl(proj, s, full) {
  return fileImgUrl(proj, s.end_file, s.end_updated_at, !full) || s.end_img_url || '';
}

async function renderProject(id) {
  $('#btn-back').classList.remove('hidden');
  $('#header-actions').innerHTML = '';
  confirmedImages = false;  // 每次进入项目都要重新确认图片
  const v = $('#view');
  v.innerHTML = '<div class="empty"><div class="spinner"></div></div>';
  try {
    const [d, bank] = await Promise.all([
      api('/api/projects/' + id),
      api('/api/wordbank').catch(() => null)
    ]);
    bankMap = {};
    if (bank && bank.words) {
      for (const w of bank.words) bankMap[String(w.en).toLowerCase()] = w;
    }
    state.project = d.project;
    try {
      const saved = JSON.parse(localStorage.getItem('ess_queue_' + id) || '[]');
      queuedOps = Array.isArray(saved) ? saved.filter(op => op && op.n && ['regen', 'modify', 'add'].includes(op.type)) : [];
    } catch (e) { queuedOps = []; }
    // 刷新/意外退出时若队列正在执行 → 自动续跑（只恢复"执行中"的队列，未发送的不自动跑）
    const wasRunning = localStorage.getItem('ess_qrun_' + id) === '1';
    if (wasRunning && queuedOps.length) {
      localStorage.removeItem('ess_qrun_' + id);
      toast('检测到未完成的生成队列，自动继续 ⏳');
      setTimeout(() => { if (queuedOps.length && !queueRunning) runQueuedOps(); }, 1200);
    }
    setTitle(d.project.title || d.project.theme);
    renderProjectView();
    startPolling(id);
  } catch (e) {
    v.innerHTML = `<div class="empty"><span class="big">😵</span>${esc(e.message)}</div>`;
  }
}

function renderProjectView() {
  const p = state.project;
  if (!p) return;
  saveQueue();
  const v = $('#view');

  let html = '';

  // 单词卡（核心单词 + 纯色底图 + 单词库复习信息）
  if (p.words && p.words.length) {
    html += `<div class="section"><div class="section-title">🎯 核心单词<span style="font-weight:400;font-size:12px;color:#9a8a7d">取自 0-1000 启蒙词库 · 按艾宾浩斯遗忘曲线安排复习</span></div>`;
    html += '<div class="opt-row" style="margin-bottom:0"><button class="btn primary sm" id="gen-word-imgs">✨ 生成单词图</button>';
    const missingW = p.words.filter((w, i) => !(p.word_cards && p.word_cards[i] && p.word_cards[i].file) && !w.img_url);
    if (missingW.length) html += `<span class="muted" style="font-size:12px">还有 ${missingW.length} 张未生成，可整批生成或逐个生成</span>`;
    html += '</div><div class="words-row">';
    for (let i = 0; i < p.words.length; i++) {
      const w = p.words[i];
      const card = p.word_cards && p.word_cards[i] ? p.word_cards[i] : {};
      let src;
      const fullSrc = fileImgUrl(p, card.file, card.updated_at, false) || card.img_url || '';
      if (card.file) {
        src = `/img?project=${encodeURIComponent(p.id)}&file=${encodeURIComponent(card.file)}&v=${card.updated_at ? encodeURIComponent(card.updated_at) : ''}&thumb=1`;
        if (TOKEN) src += '&token=' + encodeURIComponent(TOKEN);
      } else {
        src = card.img_url || '';
      }
      const busy = busyWords.has(i);
      const bk = bankMap[String(w.en).toLowerCase()] || null;
      let review = '';
      if (bk) {
        const times = (bk.seen_count || 0) + 1;
        review = bk.due
          ? `<span class="due-tag">🔔 待复习（第 ${times} 次）</span>`
          : `<span class="bank-tag">已复习 ${bk.seen_count} 次 · 下次 ${bk.next_review}</span>`;
      }
      html += `<div class="word-card">
        <div class="word-img-wrap">
          ${busy ? '<div class="img-loading"><div class="spinner"></div><div>AI 生成中…</div></div>'
                 : (src ? `<img src="${esc(src)}" loading="lazy" onclick="previewImage('${esc(fullSrc)}')">`
                        : '<div class="img-loading"><div class="spinner"></div><div>未生成</div></div>')}
        </div>
        <div class="word-actions">
          ${review}
          <button class="btn sm" data-wregen="${i}" ${busy ? 'disabled' : ''}>🔄 ${src ? '重新生成' : '生成卡片'}</button>
          <button class="btn sm" data-wmodify="${i}" ${busy ? 'disabled' : ''}>✏️ 修改</button>
        </div>
      </div>`;
    }
    html += '</div></div>';
  }

  // 故事文本（中文 + 英语版）
  if (p.story) {
    html += `<div class="section"><div class="section-title">📖 中文记忆小故事</div><div class="story-box">${esc(p.story)}</div></div>`;
  }
  if (p.story_en) {
    html += `<div class="section"><div class="section-title">🌍 English Story（约 1 分半 · 简单句）<span style="font-weight:400;font-size:12px;color:#9a8a7d">适合口播/配音</span></div>
      <div class="story-box en">${esc(p.story_en)}</div>
      <div class="opt-row" style="margin-bottom:0"><button class="btn sm" id="regen-eng">🔄 重新生成英语版</button></div></div>`;
  } else {
    html += `<div class="section"><div class="section-title">🌍 English Story（约 1 分半）</div>
      <div class="story-box en">英语版尚未生成</div>
      <div class="opt-row" style="margin-bottom:0"><button class="btn primary sm" id="regen-eng">✨ 生成英语版</button></div></div>`;
  }

  // 角色形象参考图（每个故事角色一张；该角色的画面生成/重新生成自动以它为 reference）
  const chars = p.character_list || [];
  const crefBusyAll = busyCreFs.size > 0;
  html += `<div class="section"><div class="section-title">🧸 角色形象参考图<span style="font-weight:400;font-size:12px;color:#9a8a7d">每个角色一张参考图 · 对应角色的画面生成/重新生成时自动引用 · 跨幕形象一致</span></div>
  <div style="display:flex;gap:14px;flex-wrap:wrap;justify-content:center">`;
  for (const ch of chars) {
    const ref = (p.character_refs || {})[ch.key] || {};
    const rbusy = crefBusyAll || busyCreFs.has(ch.key);
    const has = !!(ref.file || ref.img_url);
    const csrc = fileImgUrl(p, ref.file, ref.updated_at, true) || ref.img_url || '';
    const cfull = fileImgUrl(p, ref.file, ref.updated_at, false) || ref.img_url || '';
    html += `<div style="flex:0 0 172px;background:#fff;border-radius:14px;border:1px solid #f0e0cc;overflow:hidden">
      <div class="char-ref-img">
        ${rbusy ? '<div class="img-loading"><div class="spinner"></div><div>AI 生成中…</div></div>'
          : (has ? `<img src="${esc(csrc)}" loading="lazy" onclick="previewImage('${esc(cfull)}')">`
                 : '<div class="img-loading"><div class="spinner"></div><div>未生成</div></div>')}
        ${!rbusy && ref.qc_ok === false
          ? `<span style="position:absolute;left:6px;bottom:6px;z-index:3;background:#ff9800;color:#fff;font-size:10px;font-weight:700;padding:2px 7px;border-radius:12px" title="校验未通过：${esc((ref.qc_issues || []).join('；'))}">⚠️ 校验未过</span>`
          : (!rbusy && ref.qc_ok === true
            ? `<span style="position:absolute;left:6px;bottom:6px;z-index:3;background:rgba(76,175,80,.9);color:#fff;font-size:10px;font-weight:700;padding:2px 7px;border-radius:12px">✓ 已校验</span>` : '')}
      </div>
      <div style="padding:8px 10px 10px;text-align:center">
        <div style="font-weight:700;font-size:14px;color:#8a6d50">${esc(ch.zh || ch.key)}</div>
        <div style="font-size:10px;color:#b39a7d;margin:2px 0 8px;max-width:152px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(ch.en)}">${esc(ch.en)}</div>
        <div style="display:flex;justify-content:center;gap:6px;flex-wrap:wrap">
          ${has
            ? `<button class="btn sm" data-cref="regen" data-key="${esc(ch.key)}" ${rbusy ? 'disabled' : ''}>🔄 重新生成</button>
               <button class="btn sm" data-cref="modify" data-key="${esc(ch.key)}" ${rbusy ? 'disabled' : ''}>✏️ 修改</button>
               <button class="btn sm ghost danger" data-cref="del" data-key="${esc(ch.key)}" ${rbusy ? 'disabled' : ''} title="删除">🗑</button>`
            : `<button class="btn primary sm" data-cref="generate" data-key="${esc(ch.key)}" ${rbusy ? 'disabled' : ''}>✨ 生成</button>`}
        </div>
      </div>
    </div>`;
  }
  html += `</div><p class="muted" style="font-size:12px;margin:10px 0 0">角色的画面（主角幕 / 该动物幕）在<span style="color:#8a6d50">生成或重新生成</span>时自动以对应参考图为 reference 图生图。角色清单由各幕台词解析得出——其他角色会随着画面解析自动出现在这里。已生成的旧照片需重新生成才会套用参考图。</p></div>`;

  // 场景（每幕默认 1 张照片，可手动添加多张；每张可重新生成/修改）
  const scenes = p.scenes || [];
  const missing = scenes.filter(s => !(s.photos || []).length && !s.img_url);
  html += '<div class="section"><div class="section-title">🖼️ 故事配图<span style="font-weight:400;font-size:12px;color:#9a8a7d">每幕默认 1 张 · 可添加更多 · 点击图片可预览</span></div>';
  html += `<div class="opt-row">
    <button class="btn primary sm" id="gen-all" ${missing.length ? '' : 'disabled'}>一键生成全部图片${missing.length ? `（缺 ${missing.length} 幕）` : ''}</button>
    <span class="muted" style="font-size:12px">照片可逐个重新生成 / 修改，也可为某幕添加更多</span>
  </div>`;
  // 待生成操作列表：重新生成/修改/添加照片先收集到这里，最后一起发送执行
  if (queuedOps.length) {
    const opText = (op, i) => {
      let t = op.type === 'add' ? '➕ 添加照片' + (op.prompt ? '：' + op.prompt : '') : (op.type === 'modify' ? '✏️ 修改：' + (op.instruction || '') : '🔄 重新生成');
      if (t.length > 34) t = t.slice(0, 34) + '…';
      return `<div style="display:flex;align-items:center;gap:6px;background:#fff8ef;border:1px solid #f0dcbc;border-radius:10px;padding:6px 10px;margin-bottom:6px">
        <span style="flex:1;font-size:13px">第 ${op.n} 幕${op.photoIdx !== undefined ? ' 照片' + (op.photoIdx + 1) : ''} · ${esc(t)}</span>
        ${op.type === 'modify' ? `<button class="btn sm ghost" data-editop="${i}">✏️ 改描述</button>` : ''}
        <button class="btn sm ghost" data-delop="${i}">✕</button>
      </div>`;
    };
    html += `<div style="border:1px solid #ffe0b8;background:#fff8ef;border-radius:14px;padding:10px 12px;margin-bottom:12px">
      <div class="label" style="margin:0 0 6px">📋 待生成图片操作（${queuedOps.length} 项）</div>
      ${queuedOps.map(opText).join('')}
      ${queueRunning
        ? '<p class="muted" style="font-size:12px;margin:8px 0 0">⏳ 正在按列表依次生成，未轮到的照片显示"等待生成中…"</p>'
        : `<div class="opt-row" style="margin:8px 0 0">
        <button class="btn primary sm" id="run-ops">🚀 发送生成</button>
        <button class="btn ghost sm" id="clear-ops">清空列表</button>
      </div>`}
    </div>`;
  }
  html += '<div class="scene-grid">';
  for (const s of scenes) {
    const photos = (s.photos && s.photos.length) ? s.photos
      : (s.img_url ? [{ file: s.file, img_url: s.img_url, updated_at: s.updated_at }] : []);
    const photoBox = (pho, i) => {
      const key = s.n + ':' + i;
      const busy = busyScenes.has(key);
      const src = fileImgUrl(p, pho.file, pho.updated_at, true) || pho.img_url || '';
      const full = fileImgUrl(p, pho.file, pho.updated_at, false) || pho.img_url || '';
      // 队列标记：该照片在待生成列表中（重新生成/修改）
      const pendOp = queuedOps.find(op => op.n === s.n && op.photoIdx === i && (op.type === 'regen' || op.type === 'modify'));
      const pendTag = pendOp
        ? `<div style="position:absolute;inset:0;z-index:2;background:rgba(255,107,53,.30);display:flex;align-items:center;justify-content:center;cursor:default">
            <span style="background:${queueRunning ? 'rgba(90,90,90,.92)' : 'rgba(255,107,53,.94)'};color:#fff;font-size:14px;font-weight:700;padding:6px 16px;border-radius:22px;box-shadow:0 2px 10px rgba(0,0,0,.25)">${queueRunning ? '⏳ 排队等待' : (pendOp.type === 'modify' ? '✏️ 待修改' : '🔄 待重新生成')}</span>
          </div>` : '';
      return `<div style="flex:1;min-width:0" ${photos.length > 1 ? `draggable="true" data-dragphoto="${s.n}" data-photo="${i}" title="拖动调整顺序（决定视频首尾帧）"` : ''}>
      <div style="font-size:11px;color:#9a8a7d;margin:2px 0 4px">照片 ${i + 1}${i === 0 ? '（默认/起始帧）' : (i === photos.length - 1 && photos.length > 1 ? '（结束帧）' : '')}${src ? '' : '（未生成）'}</div>
      <div class="img-wrap" style="position:relative">
        ${pendTag}
        ${busy ? '<div class="img-loading"><div class="spinner"></div><div>AI 生成中…</div></div>'
            : (queueRunning && pendOp ? '<div class="img-loading"><div class="spinner"></div><div>等待生成中…</div></div>'
            : (src ? `<img src="${esc(src)}" loading="lazy" onclick="previewImage('${esc(full)}')">`
                  : '<div class="img-loading"><div class="spinner"></div><div>未生成</div></div>'))}
      ${(pho.last_op === 'regen' || pho.last_op === 'modify')
        ? `<span style="position:absolute;left:6px;top:6px;z-index:3;background:rgba(70,130,180,.92);color:#fff;font-size:10px;font-weight:700;padding:2px 8px;border-radius:12px" title="这张照片最近一次的操作">${pho.last_op === 'modify' ? '✏️ 已修改' : '↻ 已重新生成'}${pho.last_op_at ? ' ' + esc(String(pho.last_op_at).slice(11, 16)) : ''}</span>`
        : ''}
      ${pho.qc_ok === false
        ? `<span style="position:absolute;left:6px;bottom:6px;z-index:3;background:#ff9800;color:#fff;font-size:10px;font-weight:700;padding:2px 7px;border-radius:12px" title="校验未通过：${esc((pho.qc_issues || []).join('；'))}">⚠️ 校验未过</span>`
        : (pho.qc_ok === true
          ? `<span style="position:absolute;left:6px;bottom:6px;z-index:3;background:rgba(76,175,80,.9);color:#fff;font-size:10px;font-weight:700;padding:2px 7px;border-radius:12px">✓ 已校验</span>`
          : '')}
      </div>
      <div class="actions">
        <button class="btn sm" data-act="regen" data-n="${s.n}" data-photo="${i}" ${busy ? 'disabled' : ''}>🔄 ${src ? '重新生成' : '生成'}</button>
        <button class="btn sm" data-act="modify" data-n="${s.n}" data-photo="${i}" ${busy ? 'disabled' : ''}>✏️ 修改</button>
        ${photos.length > 1
          ? `<button class="btn sm ghost" data-movephoto="${s.n}" data-photo="${i}" data-dir="-1" ${(busy || i === 0) ? 'disabled' : ''} title="前移（第 1 张=默认/起始帧）">⬅</button>` +
            `<button class="btn sm ghost" data-movephoto="${s.n}" data-photo="${i}" data-dir="1" ${(busy || i === photos.length - 1) ? 'disabled' : ''} title="后移">➡</button>`
          : ''}
        <button class="btn sm danger" data-delphoto="${s.n}" data-photo="${i}" ${busy ? 'disabled' : ''}>🗑️ 删除</button>
      </div>
    </div>`;
    };
    const addPending = queuedOps.filter(op => op.n === s.n && op.type === 'add').length;
    html += `<div class="scene-card" data-n="${s.n}">
      <div class="num-badge">第${s.n}幕</div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        ${photos.map((pho, i) => photoBox(pho, i)).join('')}
        <button class="btn sm ghost" data-addphoto="${s.n}" style="align-self:flex-start;margin-top:22px">➕ 添加照片${addPending ? `（${addPending}）` : ''}</button>
      </div>
      <div class="body">
        <div class="s-text">${esc(s.text)}</div>
        ${s.text_en ? `<div class="s-text-en">${esc(s.text_en)}</div>` : ''}
        <div class="actions">
          <button class="btn sm ghost" data-split="${s.n}">✂️ 切分台词</button>
        </div>
      </div>
    </div>`;
  }
  html += '</div></div>';

  // 视频
  html += renderVideosHTML(p);

  v.innerHTML = html;

  // 事件
  $('#gen-all').addEventListener('click', genAllImages);
  const reEng = $('#regen-eng');
  if (reEng) reEng.addEventListener('click', genEnglish);
  // 单词图片事件
  const gwBtn = $('#gen-word-imgs');
  if (gwBtn) gwBtn.addEventListener('click', genAllWordImages);
  for (const el of v.querySelectorAll('[data-cref]')) {
    el.addEventListener('click', () => {
      const act = el.dataset.cref;
      const key = el.dataset.key || 'protagonist';
      if (act === 'del') confirmDeleteCharacterRef(key);
      else if (act === 'modify') openCharacterRefModify(key);
      else characterRefAction(act, null, key);
    });
  }
  for (const el of v.querySelectorAll('[data-wregen]')) {
    el.addEventListener('click', () => {
      const idx = parseInt(el.dataset.wregen, 10);
      genWordImage(idx);
    });
  }
  for (const el of v.querySelectorAll('[data-wmodify]')) {
    el.addEventListener('click', () => openWordModifyModal(parseInt(el.dataset.wmodify, 10)));
  }
  for (const el of v.querySelectorAll('[data-act]')) {
    el.addEventListener('click', () => {
      const n = parseInt(el.dataset.n, 10);
      const photo = parseInt(el.dataset.photo || '0', 10);
      if (el.dataset.act === 'regen') queuePhotoOp({ type: 'regen', n, photoIdx: photo });
      else openModifyModal(n, photo);
    });
  }
  for (const el of v.querySelectorAll('[data-addphoto]')) {
    el.addEventListener('click', () => openAddPhotoModal(parseInt(el.dataset.addphoto, 10)));
  }
  const runOps = $('#run-ops');
  if (runOps) runOps.addEventListener('click', runQueuedOps);
  const clearOps = $('#clear-ops');
  if (clearOps) clearOps.addEventListener('click', () => { queuedOps = []; renderProjectView(); });
  for (const el of v.querySelectorAll('[data-delop]')) {
    el.addEventListener('click', () => {
      queuedOps.splice(parseInt(el.dataset.delop, 10), 1);
      renderProjectView();
    });
  }
  for (const el of v.querySelectorAll('[data-editop]')) {
    el.addEventListener('click', () => openQueueModifyEditor(parseInt(el.dataset.editop, 10)));
  }
  for (const el of v.querySelectorAll('[data-delphoto]')) {
    el.addEventListener('click', () => confirmDeletePhoto(parseInt(el.dataset.delphoto, 10), parseInt(el.dataset.photo, 10)));
  }
  for (const el of v.querySelectorAll('[data-split]')) {
    el.addEventListener('click', () => openSplitModal(parseInt(el.dataset.split, 10)));
  }
  for (const el of v.querySelectorAll('[data-movephoto]')) {
    el.addEventListener('click', () => moveScenePhoto(
      parseInt(el.dataset.movephoto, 10), parseInt(el.dataset.photo, 10), parseInt(el.dataset.dir, 10)));
  }
  // 照片拖拽排序（多张图的幕）：拖到哪张上就落到它的位置
  let dragPhoto = null;
  for (const el of v.querySelectorAll('[data-dragphoto]')) {
    el.addEventListener('dragstart', (e) => {
      dragPhoto = { n: parseInt(el.dataset.dragphoto, 10), idx: parseInt(el.dataset.photo, 10) };
      el.style.opacity = '0.45';
      try { e.dataTransfer.setData('text/plain', 'photo'); } catch (err) { /* ignore */ }
      if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
    });
    el.addEventListener('dragend', () => { el.style.opacity = ''; el.style.outline = ''; dragPhoto = null; });
    el.addEventListener('dragover', (e) => { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'move'; el.style.outline = '3px dashed #ff6b35'; });
    el.addEventListener('dragleave', () => { el.style.outline = ''; });
    el.addEventListener('drop', (e) => {
      e.preventDefault();
      el.style.outline = '';
      if (!dragPhoto) return;
      const n = parseInt(el.dataset.dragphoto, 10);
      const to = parseInt(el.dataset.photo, 10);
      const from = dragPhoto.idx;
      dragPhoto = null;
      if (from !== to) movePhotoTo(n, from, to);
    });
  }
  for (const el of v.querySelectorAll('[data-vdel]')) {
    el.addEventListener('click', () => { markVideoSeen(el.dataset.vdel); confirmDeleteVideo(el.dataset.vdel); });
  }
  for (const el of v.querySelectorAll('[data-vretry]')) {
    el.addEventListener('click', () => { markVideoSeen(el.dataset.vretry); retryVideo(el.dataset.vretry); });
  }
  for (const el of v.querySelectorAll('[data-vregen]')) {
    el.addEventListener('click', () => { markVideoSeen('c' + el.dataset.vregen); regenVideo(parseInt(el.dataset.vregen, 10)); });
  }
  for (const el of v.querySelectorAll('[data-vedit]')) {
    el.addEventListener('click', () => { markVideoSeen(el.dataset.vedit); openVideoEditModal(el.dataset.vedit, el.dataset.vmode); });
  }
  // 点击查看/播放刚完成的视频 → 消除「🆕 刚完成」标记（不重渲染，不打断播放）
  for (const el of v.querySelectorAll('.video-box video')) {
    const box = el.closest('.video-box');
    const task = box && box.dataset.task;
    if (!task) continue;
    const markSeen = () => {
      markVideoSeen(task);
      freshDoneVideos.delete(task);
      clearVideoFresh(box);
    };
    el.addEventListener('click', markSeen);
    el.addEventListener('play', markSeen);
  }
  const vbb = $('#video-batch-btn');
  if (vbb) vbb.addEventListener('click', openVideoBatchModal);
  const cb = $('#collect-btn');
  if (cb) cb.addEventListener('click', openCollectModal);
  const pb = $('#pdf-btn');
  if (pb) pb.addEventListener('click', genStoryPdf);
  const vf = $('#voice-file');
  if (vf) vf.addEventListener('change', () => { voiceFiles = Array.from(vf.files || []); });
  const vub = $('#voice-upload-btn');
  if (vub) vub.addEventListener('click', uploadVoiceover);
  const vcb = $('#voice-clear-btn');
  if (vcb) vcb.addEventListener('click', clearVoiceover);
  const sb = $('#srt-btn');
  if (sb) sb.addEventListener('click', genSubtitles);
  const cib = $('#confirm-images-btn');
  if (cib) cib.addEventListener('click', async () => {
    try {
      await api(`/api/projects/${p.id}/images/confirm`, { method: 'POST', body: {} });
      confirmedImages = true;
      renderProjectView();
      toast('图片已确认 ✅ 视频将以这两张图为首尾帧');
    } catch (e) {
      toast(e.message);
    }
  });
  const vr = $('#video-reset-btn');
  if (vr) vr.addEventListener('click', () => {
    modal(`<h3>↩️ 重置视频</h3>
      <p>将删除本项目的全部视频记录，回到「确认图片 → 生成视频」这一步。图片和故事不受影响。</p>
      <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
      <button class="btn danger" id="m-ok">确定重置</button></div>`);
    $('#m-cancel').addEventListener('click', closeModal);
    $('#m-ok').addEventListener('click', async () => {
      closeModal();
      showLoading('正在重置视频…');
      try {
        await api(`/api/projects/${p.id}/videos/reset`, { method: 'POST', body: {} });
        const d = await api('/api/projects/' + p.id);
        state.project = d.project;
        confirmedImages = false;
        hideLoading();
        toast('视频已重置，回到图片确认阶段 ✅');
        renderProjectView();
      } catch (e) {
        hideLoading();
        toast(e.message);
      }
    });
  });
}

function previewImage(src) {
  modal(`<img src="${esc(src)}" style="width:100%;border-radius:12px;display:block">`, true);
  const mask = $('#modal-root .mask');
  if (mask) mask.addEventListener('click', e => { if (e.target === mask) closeModal(); });
}

function renderVideosHTML(p) {
  const scenes = p.scenes || [];
  const videos = p.videos || [];
  const allScenes = scenes.length > 0;
  const allHaveImage = scenes.every(s => scenePhotosArr(p, s).length > 0);
  const activeExists = videos.some(v => {
    if (v.status === 'queued') return true; // 等待提交中也算生成中
    if (!v.task) return false;
    return !['completed', 'succeeded', 'done', 'success', 'failed', 'error', 'canceled'].includes(v.status);
  });
  const isDoneV = v => ['completed', 'succeeded', 'done', 'success'].includes(v.status);
  // 该幕至少有一张照片即可生成视频（视频用哪些照片在弹窗里选）
  const pickedReady = s => scenePhotosArr(p, s).length > 0;
  const allDone = videos.length > 0 && scenes.every(s => {
    if (!pickedReady(s)) return false;
    return videos.filter(v => v.center === s.n).some(isDoneV);
  });
  const missing = scenes.filter(s => {
    if (!pickedReady(s)) return false;
    return !videos.filter(v => v.center === s.n).some(isDoneV);
  });

  let html = '<div class="section"><div class="section-title"><span>🎬 生成视频<span style="font-weight:400;font-size:12px;color:#9a8a7d;margin-left:6px">每幕只保留一个视频 · 重新生成会直接替换</span></span><button class="btn ghost sm" id="video-reset-btn">↩️ 重置</button></div>';
  if (videos.length) {
    const cnt = { done: 0, gen: 0, queue: 0, fail: 0 };
    for (const v of videos) {
      if (v.url && ['completed', 'succeeded', 'done', 'success'].includes(v.status)) cnt.done++;
      else if (v.task === null && v.status === 'queued') cnt.queue++;
      else if (['failed', 'error', 'canceled'].includes(v.status) || (v.error && !(v.url && ['completed','succeeded','done','success'].includes(v.status)))) cnt.fail++;
      else cnt.gen++;
    }
    html += `<div class="opt-row" style="margin:0 0 10px;gap:10px;flex-wrap:wrap">
      <span class="tag" style="background:rgba(76,175,80,.15);color:#2e7d32">✅ 已完成 ${cnt.done}</span>
      <span class="tag" style="background:rgba(255,107,53,.15);color:#d9531e">🎬 生成中 ${cnt.gen}</span>
      <span class="tag" style="background:#eee;color:#666">⏳ 排队 ${cnt.queue}</span>
      ${cnt.fail ? `<span class="tag" style="background:#fdecec;color:#d9534f">❌ 失败 ${cnt.fail}</span>` : ''}
    </div>`;
  }
  html += '<div class="video-box">';

  if (!allScenes) {
    // 故事尚未生成
    html += '<p class="muted">请先创建故事</p>';
  } else if (!allHaveImage) {
    // 图片未全部生成
    html += '<button class="btn primary block" disabled>🎬 生成视频</button>';
    html += `<p class="muted" style="font-size:12px;margin:8px 0 0">请先完成全部 ${scenes.length} 幕的开始+结束两张图片，确认无误后再生成视频</p>`;
  } else if (allDone) {
    // 全部视频已完成
    html += '<p class="muted" style="font-size:12px;margin:0">✅ 全部场景视频已生成，可在下方重新生成任一幕的视频</p>';
  } else if (!confirmedImages) {
    // 图片已全部生成，等待用户确认
    html += '<button class="btn primary block" id="confirm-images-btn">✅ 我已确认所有图片，下一步</button>';
    html += '<p class="muted" style="font-size:12px;margin:8px 0 0">请检查每张图片是否满意，可重新生成或修改。确认后进入视频生成</p>';
  } else {
    // 已确认，可以生成视频
    html += `<button class="btn primary block" id="video-batch-btn" ${activeExists ? 'disabled' : ''}>
      🎬 生成视频${missing.length ? `（剩余 ${missing.length} 个）` : ''}</button>`;
    html += '<p class="muted" style="font-size:12px;margin:8px 0 0">点击后可为每幕填写提示词并选择时长 · 选用两张图=首尾帧衔接，只选一张=单图动态化 · 每 32 秒提交一幕（API 限速）</p>';
    if (activeExists) {
      html += '<p class="muted" style="font-size:12px;margin:4px 0 0">⏳ 已有视频生成中，完成后方可提交新任务</p>';
    }
  }

  // 一键收集：把视频/图片/单词卡/英文台词整理拷贝到本地目录（剪辑用）
  html += `<div class="opt-row" style="margin:12px 0 0;padding-top:10px;border-top:1px dashed #eadfd3">
    <button class="btn sm" id="pdf-btn" ${busyPdf ? 'disabled' : ''}>${busyPdf ? '⏳ 生成中…' : '📄 生成故事PDF'}</button>
    <button class="btn sm" id="collect-btn" ${busyCollect ? 'disabled' : ''}>${busyCollect ? '⏳ 收集中…' : '📦 一键收集素材'}</button>
    <span class="muted" style="font-size:12px">收集：视频/图片/单词卡/台词 + 配音MP3 + 双语字幕 · PDF：A4 绘本</span>
  </div>
  <div class="video-box" style="margin-top:12px">
    <div class="label" style="margin:0 0 8px">🎤 配音与双语字幕</div>
    <div class="opt-row" style="margin:0 0 8px">
      <input type="file" id="voice-file" accept="audio/*" multiple style="font-size:12px;max-width:280px">
      <button class="btn sm" id="voice-upload-btn" ${busyVoice ? 'disabled' : ''}>${busyVoice ? '⏳ 上传拼接中…' : '⬆️ 上传配音（可多选，自动按顺序拼接）'}</button>
      ${(p.voiceover_files || []).length ? `<button class="btn sm ghost danger" id="voice-clear-btn" ${busyVoice ? 'disabled' : ''}>🗑 清空重传</button>` : ''}
    </div>
    ${(p.voiceover_files || []).length ? `<div class="muted" style="font-size:12px;margin:0 0 8px">已上传分段（按顺序拼接）：${(p.voiceover_files || []).map((it, k) => `${k + 1}.${esc(it.name || it.file)}${it.duration ? '（' + Math.round(it.duration) + 's）' : ''}`).join('、')}</div>` : ''}
    ${p.voiceover ? `<div style="margin:0 0 10px">
      <audio controls src="/audio?project=${encodeURIComponent(p.id)}&file=${encodeURIComponent(p.voiceover.file)}${TOKEN ? '&token=' + encodeURIComponent(TOKEN) : ''}" style="width:100%;max-width:560px;height:36px"></audio>
      <div class="muted" style="font-size:12px;margin-top:2px">${esc(p.voiceover.name || p.voiceover.file)} · 时长约 ${Math.round(p.voiceover.duration || 0)} 秒（${esc(p.voiceover.updated_at)}）</div>
    </div>` : '<p class="muted" style="font-size:12px;margin:0 0 8px">还没有上传配音。上传后可按台词生成双语字幕。</p>'}
    <div class="opt-row" style="margin:0">
      <button class="btn sm primary" id="srt-btn" ${busyVoice || !(p.voiceover && p.voiceover.file) ? 'disabled' : ''}>📝 生成双语字幕(SRT)</button>
      ${p.subtitles ? `<a class="btn sm ghost" href="/audio?project=${encodeURIComponent(p.id)}&file=${encodeURIComponent(p.subtitles.file)}&download=1${TOKEN ? '&token=' + encodeURIComponent(TOKEN) : ''}">⬇️ 下载 ${esc(p.subtitles.file)}</a>` : ''}
    </div>
    <p class="muted" style="font-size:12px;margin:6px 0 0">字幕按各幕台词长度在配音时长内分配时间轴（英文+中文对照 SRT），可直接导入剪映等剪辑软件</p>
  </div>`;
  if (p.collect_path) {
    html += `<p class="muted" style="font-size:12px;margin:8px 0 0">📁 上次收集到：<span style="color:#8a6d50">${esc(p.collect_path)}</span>${p.collect_at ? '（' + esc(p.collect_at) + '）' : ''}</p>`;
  }

  html += '</div>';

  // 每幕视频分组：每幕只保留一个视频；某幕删光后仍保留位置，可随时重新生成
  const groups = new Map();
  for (const v of videos) {
    const key = v.center || 0; // 0 = 无归属记录（旧版衔接等）
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(v);
  }
  const slotScenes = scenes.filter(s => pickedReady(s)); // 有照片的幕才有视频位
  if (slotScenes.length || videos.length) {
    html += '<div style="margin-top:14px">';
    for (const s of slotScenes) {
      const recs = groups.get(s.n) || [];
      const sceneActive = recs.some(v => {
        if (v.status === 'queued') return true;
        if (!v.task) return false;
        return !['completed', 'succeeded', 'done', 'success', 'failed', 'error', 'canceled'].includes(v.status);
      });
      html += `<div class="video-group"><div class="group-head">
        <div class="t">第${s.n}幕</div>
        <button class="btn ghost sm" data-vregen="${s.n}" ${sceneActive ? 'disabled' : ''}>✨ 新生成此幕</button>
      </div><div class="video-cards">`;
      if (recs.length) {
        for (const v of recs) html += renderVideoCard(v);
      } else {
        // 版本删光后的空位：保留这一幕的视频槽位，方便直接重新生成
        html += `<div class="video-box" style="display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;min-height:120px;background:#fbf6ee;border:1.5px dashed #e3d5c0;border-radius:10px;color:#9a8a7d">
          <div style="font-size:30px">🎬</div>
          <div style="font-size:13px;text-align:center">此幕视频还没有生成<br><span style="font-size:12px">点上方「✨ 新生成此幕」即可重新生成</span></div>
        </div>`;
      }
      html += '</div></div>';
    }
    const orphan = groups.get(0);
    if (orphan) {
      html += '<div class="video-cards">';
      for (const v of orphan) html += renderVideoCard(v);
      html += '</div>';
    }
    html += '</div>';
  }
  html += '</div>';
  return html;
}

function st2(ov) {
  if (!ov) return '';
  if (ov.i === '🎬') return 'bar';
  if (ov.i === '📡') return 'spin';
  return '';
}

// 字幕行切分（与 SRT 生成规则一致）：先按句子结束标点切整句；超过 10 字（按中文折算，
// 中文按汉字数、英文按 2 字母≈1 字）的再按逗号/冒号拆，短句整句保留
function shortSubLines(text) {
  if (!text) return [];
  const clean = x => x.trim().replace(/^["'“”‘’«»]+/g, '');
  const zhLen = s => {
    const cn = (s.match(/[\u4e00-\u9fff]/g) || []).length;
    if (cn) return cn;
    return Math.ceil(((s.match(/[A-Za-z0-9]/g) || []).length) / 2);
  };
  const t = String(text).trim();
  const parts = t.match(/[^.!?。！？]+[.!?。！？]+["'“”‘’«»]*/g) || [];
  const tail = t.slice(parts.join('').length).trim();
  if (tail) parts.push(tail);
  const out = [];
  for (const p of parts) {
    const s = clean(p);
    if (!s) continue;
    if (zhLen(s) > 10) {
      const frags = s.match(/[^,，:：;；]+[,，:：;；]+["'“”‘’«»]*/g) || [];
      const ft = s.slice(frags.join('').length).trim();
      if (ft) frags.push(ft);
      const picked = frags.map(clean).filter(Boolean);
      if (picked.length) { out.push(...picked); continue; }
    }
    out.push(s);
  }
  return out;
}

function renderVideoCard(v) {
  const center = v.center ? '第' + v.center + '幕' : '视频';
  const idxs = v.scene_idxs || [];
  const chain = idxs.length > 1 ? idxs.map(i => '图' + (i + 1)).join('→') : '';
  const isQueued = v.task === null && v.status === 'queued';
  const done = !!(v.url && ['completed', 'succeeded', 'done', 'success'].includes(v.status));
  const failed = ['failed', 'error', 'canceled'].includes(v.status) || (v.error && !done);
  const running = !done && !failed && !isQueued;

  // 该幕台词（中英）——视频画面上叠加显示（长句切成短句，最多显示两行）
  let subEn = '', subZh = '';
  if (v.center && state.project) {
    const s = (state.project.scenes || []).find(x => x.n === v.center);
    if (s) {
      subEn = s.text_en || s.text || '';
      subZh = (s.text && s.text !== subEn) ? s.text : '';
    }
  }
  const subEnLines = shortSubLines(subEn);
  const subZhLines = shortSubLines(subZh);

  let statusText = '';
  let elapsedMin = '';
  if (v.created_at) {
    const mins = Math.max(1, Math.round((Date.now() - new Date(String(v.created_at).replace(/-/g, '/')).getTime()) / 60000));
    elapsedMin = ' · 已等待 ' + mins + ' 分钟';
  }
  if (isQueued) statusText = '⏳ 排队等待提交';
  else if (running) {
    if (v.status === 'submitting') statusText = '📡 正在提交任务';
    else if (v.progress > 0) statusText = '🎬 生成中 ' + v.progress + '%' + elapsedMin;
    else statusText = '🎬 已受理，等待平台分配' + elapsedMin;
  }
  // 未完成状态的大浮层（一眼看清哪张在排队/提交/生成）
  const OV = isQueued ? { i: '⏳', t: '排队等待生成', bg: 'rgba(100,100,100,.82)' }
    : (v.status === 'submitting' ? { i: '📡', t: '正在提交任务…', bg: 'rgba(33,110,185,.82)' }
    : (running ? { i: '🎬', t: '正在生成 ' + Math.max(3, v.progress || 0) + '%', bg: 'rgba(255,107,53,.85)' } : null));
  const clickMark = pendingVideoClicks.has('t:' + (v.task || '')) || pendingVideoClicks.has('c' + (v.center || 0));
  // 新完成的视频（本次页面加载期间完成，且用户还没点击查看过）→ 绿框标识
  let freshDone = false;
  if (done) {
    const cAt = v.completed_at ? new Date(String(v.completed_at).replace(/-/g, '/')).getTime() : 0;
    const seen = state.project ? loadSeen(state.project.id) : null;
    freshDone = ((cAt && cAt > (window.__pageLoadMs || 0)) || freshDoneVideos.has(v.task || ('c' + (v.center || 0))))
      && (!seen || !seen.has(v.task));  // 已点击查看过的（含历史记录）不再显示"刚完成"
  }
  const greenFrame = freshDone ? 'outline:3px solid #4caf50;outline-offset:2px;' : '';

  return `<div class="video-box" data-task="${esc(v.task || '')}">
    <div class="video-head">
      <div class="t">🎞 ${esc(center)}${chain ? ' <span class="muted" style="font-weight:400">衔接 ' + esc(chain) + '</span>' : ''}</div>
      <div class="video-status">${done ? '✅ 已完成' : (isQueued ? '⏳ 等待中' : (failed ? '❌ 失败' : (running ? statusText : '')))}</div>
    </div>
    ${!done && !failed ? `<div style="position:relative;aspect-ratio:16/9;background:#f4ecdf;border-radius:10px;overflow:hidden;margin-bottom:8px;${greenFrame}">
      <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;background:${OV ? OV.bg : 'rgba(0,0,0,.05)'};color:#fff">
        ${OV ? `<div style="font-size:36px">${OV.i}</div>
          <div style="font-weight:700;font-size:15px">${OV.t}</div>
          ${st2(OV) ? '<div class="spinner" style="border:3px solid rgba(255,255,255,.4);border-top-color:#fff;width:26px;height:26px"></div>' : ''}
          <div style="font-size:12px;opacity:.92">完成后自动替换这一格</div>`
        : (clickMark ? '<div style="font-weight:700;font-size:14px;color:#8a6d50">📨 已提交请求，队列处理中…</div>'
                     : '<span class="muted" style="font-size:12px">' + esc(statusText || '') + '</span>')}
      </div>
      ${st2(OV) === 'bar' ? '<div style="position:absolute;left:0;right:0;bottom:0;height:8px;background:rgba(255,255,255,.35)"><i style="display:block;height:100%;width:' + Math.max(3, v.progress || 0) + '%;background:#ff6b35"></i></div>' : ''}
    </div>`
      : (isQueued ? '<div class="progress"><i style="width:5%"></i></div>'
        : (running ? '<div class="progress"><i style="width:' + Math.max(3, v.progress || 0) + '%"></i></div>' : ''))}
    ${done ? '<div ' + (freshDone ? 'class="fresh-frame" ' : '') + 'style="position:relative">' +
      '<video controls src="' + esc(v.url) + '" preload="metadata"></video>' +
      (freshDone ? '<span class="fresh-badge" style="position:absolute;top:6px;left:6px;z-index:4;background:#4caf50;color:#fff;font-size:11px;font-weight:700;padding:2px 8px;border-radius:12px">🆕 刚完成</span>' : '') +
      (subEnLines.length ? '<div style="position:absolute;left:0;right:0;bottom:0;padding:26px 10px 8px;background:linear-gradient(transparent,rgba(0,0,0,.75));color:#fff;text-align:center;pointer-events:none">' +
        '<div style="font-size:15px;font-weight:600;line-height:1.35">' + subEnLines.slice(0, 2).map(esc).join('<br>') + (subEnLines.length > 2 ? ' …' : '') + '</div>' +
        (subZhLines.length ? '<div style="font-size:12px;opacity:.85;line-height:1.3;margin-top:2px">' + subZhLines.slice(0, 2).map(esc).join('<br>') + (subZhLines.length > 2 ? ' …' : '') + '</div>' : '') +
      '</div>' : '') +
      (clickMark ? '<div style="position:absolute;inset:0;z-index:5;background:rgba(33,110,185,.55);display:flex;align-items:center;justify-content:center"><span style="background:#fff;color:#216eb9;font-weight:700;font-size:14px;padding:6px 16px;border-radius:22px;box-shadow:0 2px 10px rgba(0,0,0,.25)">✏️ 修改已加入队列，排队生成中…</span></div>' : '') +
    '</div>' : ''}
    ${failed ? '<p class="muted" style="font-size:12px;color:#d9534f;margin:0 0 8px">' + esc(v.error || '生成失败') + '</p><button class="btn danger sm" data-vretry="' + esc(v.task || '') + '">🔁 重试</button>' : ''}
    ${(done || failed) && v.task ? '<div class="video-actions">' +
      '<button class="btn sm ghost" data-vedit="' + esc(v.task) + '" data-vmode="modify">✏️ 修改</button>' +
      '<button class="btn sm ghost" data-vedit="' + esc(v.task) + '" data-vmode="regen">🔄 重新生成</button>' +
      '<button class="btn sm danger" data-vdel="' + esc(v.task) + '">🗑️ 删除</button>' +
      '</div>' : ''}
  </div>`;
}

function renderVideosSection() {
  const p = state.project;
  if (!p) return;
  renderProjectView();
}

/* ---------------- 生图 ---------------- */
async function genScene(n, promptEn, photoIdx) {
  const p = state.project;
  if (!p) return;
  photoIdx = photoIdx || 0;
  const key = n + ':' + photoIdx;
  if (busyScenes.has(key)) return;
  busyScenes.add(key);
  renderProjectView();
  try {
    await api(`/api/projects/${p.id}/scenes`, { method: 'POST', body: { n, prompt_en: promptEn, photo_idx: photoIdx } });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    busyScenes.delete(key);
    confirmedImages = false;
    toast('第' + n + '幕照片' + (photoIdx + 1) + '已生成 ✅');
    renderProjectView();
  } catch (e) {
    busyScenes.delete(key);
    renderProjectView();
    toast(e.message);
  }
}

// 图片操作入队：重新生成 / 修改 / 添加照片先收集，最后「发送生成」一起执行
function queuePhotoOp(op) {
  queuedOps.push(op);
  toast('已加入待生成列表');
  renderProjectView();
}

// 批量执行队列里的图片操作（串行；只在对应照片卡片上转圈，页面保持可浏览）
async function runQueuedOps() {
  const p = state.project;
  if (!p || !queuedOps.length) return;
  const ops = queuedOps.slice();
  let i = 0;
  queueRunning = true;
  localStorage.setItem('ess_qrun_' + p.id, '1');
  renderProjectView();
  try {
    for (const op of ops) {
      i++;
      const key = op.n + ':' + (op.photoIdx || 0);
      busyScenes.add(key);      // 只有这张照片转圈
      renderProjectView();
      // 每项 10 分钟兜底超时：外部生图服务慢/挂时，不让队列无限等下去（服务端自己有总预算更快报错）
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 10 * 60 * 1000);
      try {
        if (op.type === 'add') {
          await api(`/api/projects/${p.id}/scenes`, { method: 'POST', body: { n: op.n, add: true, prompt_en: op.prompt || '' }, signal: ctrl.signal });
        } else if (op.type === 'modify') {
          await api(`/api/projects/${p.id}/scenes/modify`, { method: 'POST', body: { n: op.n, instruction: op.instruction, photo_idx: op.photoIdx || 0 }, signal: ctrl.signal });
        } else {
          await api(`/api/projects/${p.id}/scenes`, { method: 'POST', body: { n: op.n, photo_idx: op.photoIdx || 0 }, signal: ctrl.signal });
        }
      } catch (e) {
        const aborted = e && e.name === 'AbortError';
        clearTimeout(timer);
        throw new Error(aborted ? '等了好久还没完成，已停止等待。服务端可能仍在后台生成，稍后刷新查看' : e.message);
      }
      clearTimeout(timer);
      busyScenes.delete(key);
      queuedOps.shift();        // 完成一张移除一条，徽章同步消失
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      renderProjectView();
    }
    confirmedImages = false;
    toast('图片操作全部完成 🎉');
    renderProjectView();
  } catch (e) {
    const cur = ops[i - 1];
    if (cur) busyScenes.delete(cur.n + ':' + (cur.photoIdx || 0));
    toast('第' + i + '项执行失败：' + e.message + '（该项及剩余操作保留在列表）');
    queuedOps = ops.slice(i - 1);
    renderProjectView();
  } finally {
    queueRunning = false;
    localStorage.removeItem('ess_qrun_' + p.id);
    renderProjectView();
  }
}

// 修改待生成列表里某条「修改」操作的描述
function openQueueModifyEditor(i) {
  const op = queuedOps[i];
  if (!op || op.type !== 'modify') return;
  modal(`<h3>✏️ 修改描述：第 ${op.n} 幕照片${op.photoIdx !== undefined ? ' ' + (op.photoIdx + 1) : ''}</h3>
    <textarea id="q-instr" rows="3" style="width:100%">${esc(op.instruction || '')}</textarea>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">保存</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', () => {
    const v = $('#q-instr').value.trim();
    if (!v) { toast('描述不能为空'); return; }
    queuedOps[i].instruction = v;
    closeModal();
    renderProjectView();
    toast('已更新修改描述 ✅');
  });
}

// 为某幕添加照片：先弹窗写提示词（可留空走默认变体），确认后入队待生成
function openAddPhotoModal(n) {
  const p = state.project;
  if (!p) return;
  modal(`<h3>➕ 为第 ${n} 幕添加照片</h3>
    <p class="label">照片提示词（写你想拍的画面，英文效果更佳；留空自动用「同一场景稍后的状态」）</p>
    <textarea id="ap-prompt" rows="3" style="width:100%" placeholder="例如：the squirrel slides down the red fire pole, mid-action, dust flying"></textarea>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">加入待生成列表</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', () => {
    const prompt = $('#ap-prompt').value.trim();
    closeModal();
    queuePhotoOp({ type: 'add', n, prompt });
  });
}

// 为某幕手动添加一张新照片（队列执行）
async function addScenePhoto(n) {
  const p = state.project;
  if (!p) return;
  const key = n + ':add';
  if (busyScenes.has(key)) return;
  busyScenes.add(key);
  renderProjectView();
  try {
    await api(`/api/projects/${p.id}/scenes`, { method: 'POST', body: { n, add: true } });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    busyScenes.delete(key);
    confirmedImages = false;
    toast('已为第' + n + '幕添加新照片 ✅');
    renderProjectView();
  } catch (e) {
    busyScenes.delete(key);
    renderProjectView();
    toast(e.message);
  }
}

// 按中文标点把台词粗拆成前后两段（用户可在弹窗里手动调整）
function splitZhText(t) {
  if (!t) return ['', ''];
  const sents = t.match(/[^。！？；]*[。！？；]?/g).map(s => s.trim()).filter(Boolean);
  if (sents.length >= 2) return [sents[0], sents.slice(1).join('')];
  const half = Math.max(1, Math.floor(t.length / 2));
  return [t.slice(0, half), t.slice(half)];
}

// 切分台词：原幕保留前半，后半成为新的一幕
function openSplitModal(n) {
  const p = state.project;
  if (!p) return;
  const s = (p.scenes || []).find(x => x.n === n);
  if (!s) return;
  const [f, sc] = splitZhText(s.text || '');
  modal(`<h3>✂️ 切分第 ${n} 幕台词</h3>
    <p class="label">前半段（保留为第 ${n} 幕）</p>
    <textarea id="sp-first" rows="2" style="width:100%">${esc(f)}</textarea>
    <p class="label" style="margin-top:8px">后半段（成为新的一幕：第 ${n + 1} 幕，后续幕顺延）</p>
    <textarea id="sp-second" rows="2" style="width:100%">${esc(sc)}</textarea>
    <p class="muted" style="font-size:12px">切分后新的一幕会自动生成英语台词和图片提示词，但图片/视频需要你自己生成。原幕图片保留。</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">切分</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', async () => {
    const first = $('#sp-first').value.trim();
    const second = $('#sp-second').value.trim();
    if (!first || !second) { toast('前后两段都要填写'); return; }
    closeModal();
    showLoading('正在切分并生成新一幕…');
    try {
      await api(`/api/projects/${p.id}/scenes/split`, { method: 'POST', body: { n, first, second } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      hideLoading();
      confirmedImages = false;
      toast('已切分为两幕 ✅');
      renderProjectView();
    } catch (e) {
      hideLoading();
      toast(e.message);
    }
  });
}

// 调整某幕照片顺序（第 1 张 = 默认照片 / 视频起始帧）
async function moveScenePhoto(n, photoIdx, direction) {
  const p = state.project;
  if (!p) return;
  try {
    await api(`/api/projects/${p.id}/scenes/move-photo`, { method: 'POST', body: { n, photo_idx: photoIdx, direction } });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    toast('照片顺序已调整 ✅ 生成视频时按此顺序取首尾帧');
    renderProjectView();
  } catch (e) {
    toast(e.message);
  }
}

// 拖拽排序：把第 from 张直接拖到 to 位置（生成视频按顺序取首尾帧）
async function movePhotoTo(n, from, to) {
  const p = state.project;
  if (!p || from === to) return;
  try {
    await api(`/api/projects/${p.id}/scenes/move-photo`, { method: 'POST', body: { n, photo_idx: from, to } });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    toast('照片顺序已调整 ✅ 生成视频时按此顺序取首尾帧');
  } catch (e) {
    toast(e.message);
  }
  renderProjectView();
}

// 删除某幕的一张照片（确认后删除记录与本地文件）
function confirmDeletePhoto(n, photoIdx) {
  const p = state.project;
  if (!p) return;
  const s = (p.scenes || []).find(x => x.n === n);
  const cnt = s ? scenePhotosArr(p, s).length : 0;
  modal(`<h3>🗑️ 删除第 ${n} 幕照片 ${photoIdx + 1}${cnt > 1 ? '/' + cnt : ''}？</h3>
    <p>删除后无法恢复。已生成的视频不受影响，只是之后生成视频无法再选这张照片。</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn danger" id="m-ok">确定删除</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', async () => {
    closeModal();
    try {
      await api(`/api/projects/${p.id}/scenes/remove-photo`, { method: 'POST', body: { n, photo_idx: photoIdx } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      toast('照片已删除');
      renderProjectView();
    } catch (e) {
      toast(e.message);
    }
  });
}

// 删除某一视频版本（确认后从列表移除）
let deletingTasks = new Set();  // 删除中的视频任务，防连点重复提交
async function confirmDeleteVideo(task) {
  const p = state.project;
  if (!p || !task) return;
  modal(`<h3>🗑️ 删除这个视频？</h3>
    <p>删除后该幕将没有视频，可随时点「✨ 新生成此幕」重新生成。</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn danger" id="m-ok">确定删除</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', async () => {
    closeModal();
    if (deletingTasks.has(task)) return; // 防连点：同一任务只提交一次
    deletingTasks.add(task);
    try {
      await api(`/api/projects/${p.id}/videos/remove`, { method: 'POST', body: { task } });
      toast('视频已删除');
    } catch (e) {
      // 记录已被删掉（重复点击/多标签页/后台已替换任务）→ 删除目标已达成，按成功处理
      const msg = e.message || '';
      if (msg.includes('找不到该视频') || msg.includes('视频任务不存在')) toast('视频已删除');
      else toast(msg);
    } finally {
      deletingTasks.delete(task);
    }
    // 无论成败都重新拉取项目，界面与服务端保持一致
    try {
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
    } catch (e2) { /* 刷新失败保持原状 */ }
    renderProjectView();
  });
}

async function genAllImages() {
  const p = state.project;
  if (!p) return;
  const missing = (p.scenes || []).filter(s => !s.img_url && !((s.photos || []).length));
  if (!missing.length) return;
  let i = 0;
  try {
    for (const s of missing) {
      i++;
      busyScenes.add(s.n + ':0');   // 该幕照片位置转圈
      renderProjectView();
      await api(`/api/projects/${p.id}/scenes`, { method: 'POST', body: { n: s.n } });
      busyScenes.delete(s.n + ':0');
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      renderProjectView();
    }
    confirmedImages = false;
    toast('全部图片生成完成 🎉');
    renderProjectView();
  } catch (e) {
    toast(e.message);
    renderProjectView();
  }
}

function openModifyModal(n, photoIdx) {
  const p = state.project;
  if (!p) return;
  photoIdx = photoIdx || 0;
  const s = (p.scenes || []).find(x => x.n === n);
  if (!s) return;
  const photos = (s.photos && s.photos.length) ? s.photos
    : (s.img_url ? [{ file: s.file, img_url: s.img_url, prompt_en: s.prompt_en, updated_at: s.updated_at }] : []);
  const ph = photos[photoIdx] || {};
  modal(`<h3>✏️ 修改第 ${n} 幕照片${photos.length > 1 ? ' ' + (photoIdx + 1) + '/' + photos.length : ''}</h3>
    <p class="label">用一句话描述想怎么改（AI 会按你的描述改写图片提示词后重新生成）</p>
    <textarea id="m-instr" placeholder="例如：小兔子的围巾改成红色 / 背景换成下雨天 / 把左边的大树去掉"></textarea>
    <p class="muted" style="font-size:12px">当前提示词：${esc(ph.prompt_en || s.prompt_en || '')}</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">按描述重新生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', () => {
    const instruction = $('#m-instr').value.trim();
    if (!instruction) { toast('请先描述想怎么改'); return; }
    closeModal();
    queuePhotoOp({ type: 'modify', n, photoIdx, instruction });
  });
}

/* ---------------- 角色形象参考图 ---------------- */
function characterLabel(key) {
  const p = state.project;
  if (!p) return key;
  const ch = (p.character_list || []).find(c => c.key === key);
  return ch ? (ch.zh || ch.key) : key;
}

function openCharacterRefModify(key) {
  const p = state.project;
  if (!p) return;
  const cref = (p.character_refs || {})[key] || {};
  modal(`<h3>✏️ 修改「${esc(characterLabel(key))}」参考图</h3>
    <p class="label">用一句话描述想怎么改（AI 会按你的描述改写提示词后重新生成）</p>
    <textarea id="m-instr" placeholder="例如：把围巾改成红色 / 换上蓝色背带裤 / 耳朵再圆一点"></textarea>
    <p class="muted" style="font-size:12px">当前提示词：${esc(cref.prompt_en || '')}</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">按描述重新生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', () => {
    const instruction = $('#m-instr').value.trim();
    if (!instruction) { toast('请先描述想怎么改'); return; }
    closeModal();
    characterRefAction('modify', instruction, key);
  });
}

async function characterRefAction(action, instruction, key) {
  const p = state.project;
  if (!p || busyCreFs.size) return;
  busyCreFs.add(key);
  // 不弹全屏遮罩：卡片内转圈即可，页面保持可浏览，请求不会把界面卡死
  renderProjectView();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 10 * 60 * 1000);  // 10 分钟兜底，防止请求挂死
  try {
    await api(`/api/projects/${p.id}/character-ref`, { method: 'POST', body: { action, instruction, key }, signal: ctrl.signal });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    toast(`「${characterLabel(key)}」参考图${action === 'modify' ? '已按你的描述重新生成' : '已生成'} ✅ 之后该角色的画面将自动引用它`);
  } catch (e) {
    toast(e && e.name === 'AbortError'
      ? '等了很久还没完成，已停止等待。稍后刷新页面看看（后台可能仍在生成）'
      : e.message);
  } finally {
    clearTimeout(timer);
    busyCreFs.delete(key);
    renderProjectView();
  }
}

function confirmDeleteCharacterRef(key) {
  const p = state.project;
  if (!p) return;
  const label = characterLabel(key);
  modal(`<h3>🗑 删除「${esc(label)}」参考图</h3>
    <p>删除后，之后该角色的画面将不再引用参考图（回到纯提示词生成）。已生成的图片和视频不受影响，可随时重新生成。</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary danger" id="m-ok">确认删除</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', async () => {
    closeModal();
    try {
      await api(`/api/projects/${p.id}/character-ref`, { method: 'DELETE', body: { key } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      toast(`已删除「${esc(label)}」参考图`);
    } catch (e) {
      toast(e.message);
    }
    renderProjectView();
  });
}

/* ---------------- 故事 PDF ---------------- */
async function genStoryPdf() {
  const p = state.project;
  if (!p || busyPdf) return;
  busyPdf = true;
  renderProjectView();
  try {
    const d = await api(`/api/projects/${p.id}/story-pdf`, { method: 'POST', body: {} });
    toast('故事 PDF 已生成 ✅ 正在新窗口打开');
    const url = `/img?project=${encodeURIComponent(p.id)}&file=${encodeURIComponent(d.file)}` + (TOKEN ? '&token=' + encodeURIComponent(TOKEN) : '');
    window.open(url, '_blank');
  } catch (e) {
    toast(e.message);
  } finally {
    busyPdf = false;
    renderProjectView();
  }
}

/* ---------------- 配音与双语字幕 ---------------- */
async function uploadVoiceover() {
  const p = state.project;
  if (!p || busyVoice) return;
  if (!voiceFiles.length) { toast('请先选择音频文件（可多选）'); return; }
  busyVoice = true;
  renderProjectView();
  try {
    let lastDur = 0;
    for (const f of voiceFiles) {
      const d = await new Promise(res => {
        const a = new Audio(URL.createObjectURL(f));
        a.addEventListener('loadedmetadata', () => res(a.duration || 0));
        a.addEventListener('error', () => res(0));
        setTimeout(() => res(0), 5000);
      });
      const url = `/api/projects/${p.id}/voiceover?name=${encodeURIComponent(f.name)}&duration=${d || 0}` + (TOKEN ? '&token=' + encodeURIComponent(TOKEN) : '');
      const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: f });
      let resp = null;
      try { resp = await r.json(); } catch (e) { /* ignore */ }
      if (!r.ok || (resp && resp.ok === false)) throw new Error((resp && resp.error) || ('HTTP ' + r.status));
      lastDur = resp.duration || d || 0;
    }
    localStorage.removeItem('ess_voicedur_' + p.id);
    toast(`已上传并拼接 ${voiceFiles.length} 段配音 ✅ 总时长约 ${Math.round(lastDur)} 秒`);
    const upd = await api('/api/projects/' + p.id);
    state.project = upd.project;
  } catch (e) {
    toast(e.message);
  } finally {
    busyVoice = false;
    voiceFiles = [];
    renderProjectView();
  }
}

async function clearVoiceover() {
  const p = state.project;
  if (!p || busyVoice) return;
  busyVoice = true;
  renderProjectView();
  try {
    await api(`/api/projects/${p.id}/voiceover/clear`, { method: 'POST', body: {} });
    localStorage.removeItem('ess_voicedur_' + p.id);
    toast('已清空配音分段，可重新上传');
    const upd = await api('/api/projects/' + p.id);
    state.project = upd.project;
  } catch (e) {
    toast(e.message);
  } finally {
    busyVoice = false;
    voiceFiles = [];
    renderProjectView();
  }
}

async function genSubtitles() {
  const p = state.project;
  if (!p || busyVoice) return;
  busyVoice = true;
  renderProjectView();
  try {
    const d = await api(`/api/projects/${p.id}/subtitles`, { method: 'POST', body: {} });
    toast(`双语字幕已生成 ✅ 共 ${d.lines} 条，开始下载`);
    const url = `/audio?project=${encodeURIComponent(p.id)}&file=${encodeURIComponent(d.file)}&download=1` + (TOKEN ? '&token=' + encodeURIComponent(TOKEN) : '');
    const a = document.createElement('a');
    a.href = url;
    a.download = d.file;
    document.body.appendChild(a);
    a.click();
    a.remove();
    const upd = await api('/api/projects/' + p.id);
    state.project = upd.project;
  } catch (e) {
    toast(e.message);
  } finally {
    busyVoice = false;
    renderProjectView();
  }
}

/* ---------------- 一键收集素材 ---------------- */
function openCollectModal() {
  const p = state.project;
  if (!p || busyCollect) return;
  const lastParent = (localStorage.getItem('ess_collect_parent') || 'D:\\VideoCollect').replace(/[\\/]+$/, '');
  const safeTitle = String(p.title || p.theme || 'project').replace(/[\\/:*?"<>|]/g, '_').slice(0, 40);
  const defPath = p.collect_path || (lastParent + '\\' + safeTitle);
  modal(`<h3>📦 一键收集素材</h3>
    <p class="label">把项目素材整理拷贝到下面的文件夹（剪辑用，同名文件会覆盖）：</p>
    <div class="muted" style="font-size:12px;line-height:1.9;margin-bottom:10px">
      📁 图片\\ —— 每幕全部照片（第01幕_图1.png …）<br>
      📁 视频\\ —— 已完成的视频（第01幕.mp4，每幕一个）<br>
      📁 单词卡\\ —— 单词卡片图（01_fireman.jpg）<br>
      📄 英文台词.txt —— 每幕英文 + 中文对照<br>
      📄 英文汇总.txt —— 纯英文连读版（配音/贴字幕用）
    </div>
    <input id="collect-path" type="text" value="${esc(defPath)}" placeholder="例如 D:\\VideoCollect\\小松鼠消防员"
      style="width:100%;padding:10px 12px;border:1.5px solid #eadfd3;border-radius:12px;font-size:14px;outline:none;background:#fdfaf6">
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">开始收集</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', () => {
    const path = $('#collect-path').value.trim();
    if (!path) { toast('请先填写目标文件夹'); return; }
    closeModal();
    collectProject(path);
  });
}

async function collectProject(path) {
  const p = state.project;
  if (!p || busyCollect) return;
  busyCollect = true;
  renderProjectView();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 10 * 60 * 1000);  // 视频下载兜底
  try {
    const d = await api(`/api/projects/${p.id}/collect`, { method: 'POST', body: { path }, signal: ctrl.signal });
    localStorage.setItem('ess_collect_parent', path);
    const parts = [];
    if (d.videos) parts.push(`视频 ${d.videos}`);
    if (d.images) parts.push(`图片 ${d.images}`);
    if (d.cards) parts.push(`单词卡 ${d.cards}`);
    if (d.lines) parts.push(`台词 ${d.lines} 幕`);
    const errNote = (d.errors && d.errors.length) ? `（${d.errors.length} 项失败，详见控制台）` : '';
    toast(`收集完成 ✅ ${parts.join(' · ')} → ${d.path}${errNote}`);
    if (d.errors && d.errors.length) console.warn('[collect] 失败项:', d.errors);
  } catch (e) {
    toast(e && e.name === 'AbortError' ? '收集超时了，稍后刷新看看（部分文件可能已拷贝）' : e.message);
  } finally {
    clearTimeout(timer);
    busyCollect = false;
    renderProjectView();
  }
}

/* ---------------- 单词图 ---------------- */
function openWordModifyModal(idx) {
  const p = state.project;
  if (!p) return;
  const w = (p.words || [])[idx];
  if (!w) return;
  const card = p.word_cards && p.word_cards[idx] ? p.word_cards[idx] : {};
  modal(`<h3>✏️ 修改单词图「${esc(w.en)}」</h3>
    <p class="label">用一句话描述想怎么改（AI 会按你的描述改写图片提示词后重新生成）</p>
    <textarea id="m-instr" placeholder="例如：改成浅蓝色背景 / 把苹果放进小篮子 / 小狐狸不要出现"></textarea>
    <p class="muted" style="font-size:12px">当前提示词：${esc(card.prompt_en || '')}</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">按描述重新生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  $('#m-ok').addEventListener('click', async () => {
    const instruction = $('#m-instr').value.trim();
    if (!instruction) { toast('请先描述想怎么改'); return; }
    closeModal();
    if (busyWords.has(idx)) return;
    busyWords.add(idx);
    renderProjectView();
    try {
      await api('/api/projects/' + p.id + '/word-images', { method: 'POST', body: { idx, instruction } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      busyWords.delete(idx);
      toast('单词图已按你的描述重新生成 ✅');
      renderProjectView();
    } catch (e) {
      busyWords.delete(idx);
      renderProjectView();
      toast(e.message);
    }
  });
}

async function genWordImage(idx) {
  const p = state.project;
  if (!p || busyWords.has(idx)) return;
  busyWords.add(idx);
  renderProjectView();
  try {
    await api(`/api/projects/${p.id}/word-images`, { method: 'POST', body: { idx } });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    busyWords.delete(idx);
    toast('单词图已生成 ✅');
    renderProjectView();
  } catch (e) {
    busyWords.delete(idx);
    renderProjectView();
    toast(e.message);
  }
}

async function genAllWordImages() {
  const p = state.project;
  if (!p) return;
  const missing = (p.words || []).map((w, i) => {
    const card = p.word_cards && p.word_cards[i] ? p.word_cards[i] : {};
    return (card.file || w.img_url) ? null : i;
  }).filter(i => i !== null);
  const targets = missing.length ? missing : (p.words || []).map((w, i) => i);
  if (!targets.length) return;
  try {
    for (const idx of targets) {
      busyWords.add(idx);        // 该单词卡转圈
      renderProjectView();
      await api(`/api/projects/${p.id}/word-images`, { method: 'POST', body: { idx } });
      busyWords.delete(idx);
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      renderProjectView();
    }
    toast('单词卡全部生成完成 🎉');
    renderProjectView();
  } catch (e) {
    toast(e.message);
    renderProjectView();
  }
}

async function genEnglish() {
  const p = state.project;
  if (!p) return;
  showLoading('正在把中文故事翻译成简单英语…（约 30~60 秒）');
  try {
    const d = await api(`/api/projects/${p.id}/eng`, { method: 'POST', body: {} });
    state.project = d.project;
    hideLoading();
    toast('英语版完成 ✅');
    renderProjectView();
  } catch (e) {
    hideLoading();
    toast(e.message);
  }
}

/* ---------------- 视频 ---------------- */
// 与后端 VIDEO_PROMPT_TPL 一致的默认动态描述
const VIDEO_DEFAULT_PROMPT = "让这张绘本画面动起来：动作轻柔自然、流畅生动，保持角色的外形和服装完全不变，镜头轻微平移推拉，明亮愉快的氛围，绘本卡通风格，画面中不要出现任何文字。";

// 照片选择器：缩略图勾选，最多 2 张（1 张单图动态化，2 张首尾帧衔接），至少 1 张
function scenePhotosArr(p, scene) {
  if (scene.photos && scene.photos.length) return scene.photos;
  return scene.img_url ? [{ file: scene.file, img_url: scene.img_url, updated_at: scene.updated_at }] : [];
}

function sceneVideoPicks(s, count) {
  // 该幕上次生成视频时选用的照片顺序（持久化在 video_picks）；无效索引过滤后回退默认首尾
  const phs = (count !== undefined) ? count : null;
  const vp = (s.video_picks || []).filter(i => phs === null || i < phs);
  if (vp.length) return vp;
  return phs !== null && phs > 1 ? [0, phs - 1] : [0];
}

function photoPickerHTML(p, scene, initial, prefix) {
  const photos = scenePhotosArr(p, scene);
  if (!photos.length) return '';
  return '<div class="photo-picks" data-prefix="' + prefix + '">' + photos.map((ph, i) => {
    const src = fileImgUrl(p, ph.file, ph.updated_at, true) || ph.img_url || '';
    const on = initial.includes(i);
    return `<label class="photo-pick" data-i="${i}" style="position:relative;display:inline-flex;flex-direction:column;align-items:center;gap:3px;cursor:pointer;border:2px solid ${on ? '#4caf50' : '#e3d8c8'};border-radius:10px;padding:4px;margin:0 6px 6px 0;width:92px;background:#fff">
      <img src="${esc(src)}" style="width:82px;height:54px;object-fit:cover;border-radius:6px;display:block">
      <input type="checkbox" data-photo-i="${i}" ${on ? 'checked' : ''} style="display:none">
      <span class="pick-order" data-oi="${i}" style="position:absolute;top:8px;right:8px;background:rgba(0,0,0,.55);color:#fff;font-size:10px;font-weight:700;padding:1px 5px;border-radius:12px;display:${on ? 'inline' : 'none'}">起始帧</span>
      <span style="font-size:11px;color:#6b5b4d">照片${i + 1}${i === 0 ? '（默认）' : ''}</span>
    </label>`;
  }).join('') + '</div>';
}

function photoPickerInit(prefix) {
  // 点击缩略图切换勾选，最多 2 张；点击顺序 = 帧顺序（先点=起始帧，后点=结束帧）
  const order = [];  // 已选照片的索引（按点击顺序）
  const group = document.querySelector(`.photo-picks[data-prefix="${prefix}"]`);
  if (!group) return;
  group._pickOrder = order;
  const renderOrder = () => {
    order.forEach((idx, k) => {
      const tag = group.querySelector(`.pick-order[data-oi="${idx}"]`);
      if (tag) { tag.style.display = 'inline'; tag.textContent = k === 0 ? '① 起始帧' : '② 结束帧'; }
    });
  };
  group.querySelectorAll('.photo-pick').forEach(label => {
    const idx = parseInt(label.dataset.i, 10);
    label.addEventListener('click', ev => {
      ev.preventDefault();
      const box = label.querySelector('input[data-photo-i]');
      if (!box.checked) {
        if (order.length >= 2) { toast('最多选 2 张（先点 = 起始帧，再点 = 结束帧）'); return; }
        box.checked = true;
        order.push(idx);
      } else {
        box.checked = false;
        const pos = order.indexOf(idx);
        if (pos >= 0) order.splice(pos, 1);
      }
      label.style.borderColor = box.checked ? '#4caf50' : '#e3d8c8';
      group.querySelectorAll('.pick-order').forEach(t => { t.style.display = 'none'; });
      renderOrder();
    });
  });
  renderOrder();
}

function photoPickerGet(prefix) {
  const group = document.querySelector(`.photo-picks[data-prefix="${prefix}"]`);
  if (group && group._pickOrder) return group._pickOrder.slice(0, 2);  // 按点击顺序：首帧在前
  return Array.from(document.querySelectorAll(`.photo-picks[data-prefix="${prefix}"] input:checked`))
    .map(b => parseInt(b.dataset.photoI, 10)).slice(0, 2);
}

function openVideoBatchModal() {
  const p = state.project;
  if (!p) return;
  const scenes = p.scenes || [];
  let rows = '';
  for (const s of scenes) {
    const phs = scenePhotosArr(p, s);
    if (!phs.length) continue;
    const pre = sceneVideoPicks(s, phs.length);
    rows += `<div style="margin-bottom:10px"><div class="label" style="margin:0 0 4px">第 ${s.n} 幕${s.no_protagonist ? '（环境气氛幕）' : ''} · 选用照片（1 张单图 / 2 张首尾帧${phs.length > 1 ? '，已按顺序预选首尾' : ''}）</div>
      ${photoPickerHTML(p, s, pre, 'bp' + (s.n - 1))}
      <textarea data-vp="${s.n - 1}" rows="2" style="width:100%">${esc(VIDEO_DEFAULT_PROMPT)}</textarea>
      <div style="display:flex;align-items:center;gap:8px;margin-top:4px"><span class="muted" style="font-size:12px">本幕时长</span>
      <select data-vsec="${s.n - 1}" style="width:130px">
        <option value="5">5 秒</option>
        <option value="7" selected>7 秒（推荐）</option>
        <option value="10">10 秒</option>
      </select></div></div>`;
  }
  const estimate = Math.ceil((scenes.filter(s => scenePhotosArr(p, s).length).length * 32) / 60) + 3;
  modal(`<h3>🎬 生成视频 · 自定义提示词</h3>
    <p class="label">默认时长（每幕可单独改）</p>
    <select id="v-seconds" style="width:100%">
      <option value="5">5 秒</option>
      <option value="7" selected>7 秒（推荐）</option>
      <option value="10">10 秒</option>
    </select>
    <p class="label" style="margin-top:12px">各幕视频提示词（已填中文默认，可直接改成你的想法；每幕可单独选时长，未改的用上面默认值）</p>
    ${rows}
    <p class="muted" style="font-size:12px">提交后每 32 秒自动提交一幕（API 限速），全部大约需要 ${estimate} 分钟</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">开始生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  scenes.forEach((s, i) => { if (scenePhotosArr(p, s).length) photoPickerInit('bp' + i); });
  $('#m-ok').addEventListener('click', async () => {
    const seconds = parseInt($('#v-seconds').value, 10) || 7;
    const prompts = {};
    const pics = {};
    const secs = {};   // 每幕单独时长（scene_idx -> 秒）
    document.querySelectorAll('[data-vp]').forEach(ta => {
      const txt = ta.value.trim();
      if (txt) prompts[ta.dataset.vp] = txt;
    });
    document.querySelectorAll('[data-vsec]').forEach(sel => {
      const v = parseInt(sel.value, 10);
      if (v) secs[sel.dataset.vsec] = v;
    });
    scenes.forEach((s, i) => {
      if (!scenePhotosArr(p, s).length) return;
      const idxs = photoPickerGet('bp' + i);
      if (idxs.length) pics[i] = idxs;
    });
    closeModal();
    toast(`开始提交视频任务（限速每幕 32 秒），完成后会提示 🎬`);
    try {
      const r = await api(`/api/projects/${p.id}/videos/batch`, { method: 'POST', body: { seconds, prompts, pics, secs } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      toast(`已提交 ${r.queued} 个视频任务，排队生成中 🎬`);
      renderProjectView();
      if (r.queued > 0) startPolling(p.id);
    } catch (e) {
      toast(e.message);
    }
  });
}

async function retryVideo(taskId) {
  const p = state.project;
  if (!p) return;
  const rec = (p.videos || []).find(v => v.task === taskId);
  if (!rec) { toast('找不到该视频记录'); return; }
  toast('正在重新提交视频任务…');
  try {
    await api(`/api/projects/${p.id}/video`, {
      method: 'POST',
      body: {
        scene_idxs: rec.scene_idxs,
        num_frames: rec.num_frames || 169,
        frame_rate: rec.frame_rate || 24,
        center: rec.center,
        img_urls: rec.img_urls || []
      }
    });
    const d = await api('/api/projects/' + p.id);
    state.project = d.project;
    toast('视频任务已重新提交 🎬');
    renderProjectView();
    startPolling(p.id);
  } catch (e) {
    toast(e.message);
  }
}

// 单幕重新生成：旧版本保留，新版本排队生成，完成后可自行挑选
async function regenVideo(n) {
  const p = state.project;
  if (!p) return;
  const s = (p.scenes || []).find(x => x.n === n);
  if (!s) return;
  const photos = scenePhotosArr(p, s);
  if (!photos.length) { toast('请先生成该幕的照片'); return; }
  const rpre = sceneVideoPicks(s, photos.length);
  modal(`<h3>✨ 新生成第 ${n} 幕视频</h3>
    <p class="label">选用照片${photos.length > 1 ? `（此幕有 ${photos.length} 张，已按顺序预选首尾两张）` : ''}</p>
    ${photoPickerHTML(p, s, rpre, 'rp' + n)}
    <p class="label" style="margin-top:6px">想怎么动？填关键词或一句话（AI 会融合成完整提示词；留空 = 默认动画效果）</p>
    <textarea id="r-prompt" rows="2" style="width:100%" placeholder="例如：镜头推近、警灯闪烁、紧张气氛"></textarea>
    <p class="label" style="margin-top:10px">时长</p>
    <select id="r-seconds" style="width:100%">
      <option value="5">5 秒</option>
      <option value="7" selected>7 秒（推荐）</option>
      <option value="10">10 秒</option>
    </select>
    <p class="muted" style="font-size:12px">重新生成将<strong>直接替换</strong>当前视频（不再保留旧版本）</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">开始生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  photoPickerInit('rp' + n);
  $('#m-ok').addEventListener('click', async () => {
    const prompt = $('#r-prompt').value.trim();
    const seconds = parseInt($('#r-seconds').value, 10) || 7;
    const photoIdxs = photoPickerGet('rp' + n);
    if (!photoIdxs.length) { toast('请至少选一张照片'); return; }
    closeModal();
    pendingVideoClicks.add('c' + n);
    toast(`第 ${n} 幕视频提交中…`);
    renderProjectView();
    try {
      await api(`/api/projects/${p.id}/videos/regen`, { method: 'POST', body: { n, prompt, seconds, photo_idxs: photoIdxs } });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      pendingVideoClicks.clear();
      toast(`第 ${n} 幕新视频已排队，生成中 🎬`);
      renderProjectView();
      startPolling(p.id);
    } catch (e) {
      toast(e.message);
    }
  });
}

// 覆盖式修改/重新生成某一视频版本：弹窗填提示词和时长，生成后替换当前版本
function openVideoEditModal(task, mode) {
  const p = state.project;
  if (!p || !task) return;
  const rec = (p.videos || []).find(x => x.task === task);
  if (!rec) return;
  const isModify = mode === 'modify';
  const curPrompt = '';  // 不再展示原提示词：用户只填修改关键词，AI 融合
  const curSeconds = { 121: 5, 169: 7, 241: 10 }[rec.num_frames] || 7;
  const opts = [5, 7, 10].map(s =>
    `<option value="${s}" ${s === curSeconds ? 'selected' : ''}>${s} 秒${s === 7 ? '（推荐）' : ''}</option>`).join('');
  const vc = rec.center ? `第 ${rec.center} 幕` : '该视频';
  // 照片选择：预选该视频当时用的照片
  const sc = (p.scenes || []).find(x => x.n === rec.center);
  const photos = sc ? scenePhotosArr(p, sc) : [];
  const initialIdx = [];
  if (sc && rec.img_urls && rec.img_urls.length) {
    rec.img_urls.forEach(u => {
      const i = photos.findIndex(ph => (ph.img_url || '') === u);
      if (i >= 0 && !initialIdx.includes(i)) initialIdx.push(i);
    });
  }
  if (!initialIdx.length) initialIdx.push(0);
  const picker = sc && photos.length
    ? `<p class="label" style="margin-top:6px">选用照片${photos.length > 1 ? `（此幕有 ${photos.length} 张，可选其中 1-2 张）` : ''}</p>
       ${photoPickerHTML(p, sc, initialIdx, 'ep' + (rec.center || 0))}`
    : '';
  modal(`<h3>${isModify ? '✏️ 修改' : '🔄 重新生成'}${vc}视频</h3>
    ${picker}
    <p class="label" style="margin-top:6px">想怎么改？填关键词或一句话（AI 会理解并融合成完整提示词；留空 = 保持原提示词）</p>
    <textarea id="e-prompt" rows="2" style="width:100%" placeholder="例如：镜头拉远、警灯闪烁、火光映红天空、紧张气氛"></textarea>
    <p class="label" style="margin-top:10px">时长</p>
    <select id="e-seconds" style="width:100%">${opts}</select>
    <p class="muted" style="font-size:12px">生成完成后将替换当前的这一版${isModify ? '（按你的修改内容生成）' : '（按现有提示词重新生成，也可顺手改）'}</p>
    <div class="modal-actions"><button class="btn ghost" id="m-cancel">取消</button>
    <button class="btn primary" id="m-ok">开始生成</button></div>`);
  $('#m-cancel').addEventListener('click', closeModal);
  if (sc && photos.length) photoPickerInit('ep' + (rec.center || 0));
  $('#m-ok').addEventListener('click', async () => {
    const prompt = $('#e-prompt').value.trim();
    const seconds = parseInt($('#e-seconds').value, 10) || 7;
    const photoIdxs = sc && photos.length ? photoPickerGet('ep' + (rec.center || 0)) : null;
    if (photoIdxs !== null && !photoIdxs.length) { toast('请至少选一张照片'); return; }
    closeModal();
    pendingVideoClicks.add('t:' + task);
    toast('覆盖生成任务提交中…');
    renderProjectView();
    try {
      await api(`/api/projects/${p.id}/videos/replace`, { method: 'POST', body: Object.assign({ task, prompt, seconds }, photoIdxs !== null ? { photo_idxs: photoIdxs } : {}) });
      const d = await api('/api/projects/' + p.id);
      state.project = d.project;
      pendingVideoClicks.clear();
      toast('该版本已重新排队，完成后自动替换 ✅');
      renderProjectView();
      startPolling(p.id);
    } catch (e) {
      toast(e.message);
    }
  });
}

function startPolling(id) {
  clearInterval(pollTimer);
  pollTimer = setInterval(() => pollVideos(id), 8000);
}

async function pollVideos(id) {
  const p = state.project;
  if (!p) return;
  const active = (p.videos || []).filter(v => !['completed', 'succeeded', 'done', 'success', 'failed', 'error', 'canceled'].includes(v.status));
  if (!active.length) {
    clearInterval(pollTimer);
    pollTimer = null;
    return;
  }
  try {
    const d = await api('/api/projects/' + id);
    const fresh = d.project;
    const olds = new Set(Object.keys(state.knownVideoStatus));
    for (const v of fresh.videos || []) {
      const old2 = state.knownVideoStatus[v.task];
      state.knownVideoStatus[v.task] = v.status;
      const doneNow = ['completed', 'succeeded', 'done', 'success'].includes(v.status);
      if (!olds.has(v.task) && doneNow) {
        toast('视频生成完成 🎉 可以预览了');
      }
      if (old2 && !doneNow && doneNow === false) { /* noop */ }
      if (old2 && !['completed', 'succeeded', 'done', 'success'].includes(old2) && doneNow) {
        freshDoneVideos.add(v.task);  // 本次轮询期间完成 → 绿框标识
      }
    }
    state.project = fresh;
    renderVideosSection();
  } catch (e) { /* 网络抖动忽略 */ }
}

/* ---------------- 单词库 ---------------- */
async function renderBank() {
  setTitle('单词库');
  $('#btn-back').classList.remove('hidden');
  $('#header-actions').innerHTML = '';
  const v = $('#view');
  v.innerHTML = '<div class="empty"><div class="spinner"></div></div>';
  try {
    const d = await api('/api/wordbank');
    const words = d.words || [];
    const due = words.filter(w => w.due);
    let html = '<div class="section"><div class="section-title">📚 单词库<span style="font-weight:400;font-size:12px;color:#9a8a7d">项目核心单词自动入库 · 按艾宾浩斯遗忘曲线安排复习</span></div>';
    html += `<div class="bank-summary">
      <div class="bank-stat">共 <b>${words.length}</b> 个单词</div>
      ${due.length ? `<div class="bank-stat due">🔔 今日待复习 <b>${due.length}</b> 个</div>` : '<div class="bank-stat">🎉 今日没有待复习单词</div>'}
    </div>`;
    if (!words.length) {
      html += '<div class="empty"><span class="big">📖</span>还没有单词入库，去新建一个故事项目吧</div>';
    } else {
      html += '<div class="bank-list">';
      for (const w of words) {
        const hist = (w.history || []).slice(-5).reverse();
        html += `<div class="bank-item${w.due ? ' due' : ''}">
          <div class="bank-head">
            <span class="en">${esc(w.en)}</span>
            <span class="zh">${esc(w.zh)}</span>
            ${(w.pos || w.ipa) ? `<span class="bank-ph">${esc(w.pos || '')}${(w.pos && w.ipa) ? ' · ' : ''}${esc(w.ipa || '')}${w.bl ? ' · BL' + w.bl : ''}</span>` : ''}
            ${w.due ? '<span class="due-tag">🔔 待复习</span>' : ''}
          </div>
          <div class="bank-meta">
            <span class="tag">第 ${w.seen_count || 0} 次学习</span>
            <span class="muted" style="font-size:12px">首次：${esc(w.first_seen)}</span>
            <span class="muted" style="font-size:12px">下次复习：${w.due ? '<b style="color:#d9534f">今天</b>' : esc(w.next_review)}</span>
          </div>
          <div class="bank-history">${hist.map(h => `<a class="history-chip" href="#/p/${esc(h.project_id || '')}">${esc(h.date)} · ${esc(h.project)}</a>`).join('')}</div>
        </div>`;
      }
      html += '</div>';
    }
    html += '</div>';
    v.innerHTML = html;
  } catch (e) {
    v.innerHTML = `<div class="empty"><span class="big">😵</span>${esc(e.message)}</div>`;
  }
}

/* ---------------- 启动 ---------------- */
async function boot() {
  $('#login-btn').addEventListener('click', doLogin);
  $('#login-input').addEventListener('keydown', e => { if (e.key === 'Enter') doLogin(); });
  $('#btn-back').addEventListener('click', () => { location.hash = '#/'; });
  try {
    const d = await api('/api/health');
    if (d.authed) {
      showLogin();
    } else {
      enterApp();
    }
  } catch (e) {
    showLogin();
  }
}

function doLogin() {
  const val = $('#login-input').value.trim();
  if (!val) return;
  TOKEN = val;
  localStorage.setItem('ess_token', val);
  $('#login-err').classList.add('hidden');
  api('/api/health').then(() => {
    enterApp();
  }).catch(() => {
    TOKEN = '';
    localStorage.removeItem('ess_token');
    $('#login-err').textContent = '口令不正确';
    $('#login-err').classList.remove('hidden');
  });
}

boot();
