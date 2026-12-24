(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtTime = ts => { const d = new Date(ts * 1000); return (d.getMonth() + 1) + "月" + d.getDate() + "日 " + String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); };
  const toastEl = $("#toast");
  let toastTimer = null;
  function toast(t) { toastEl.textContent = t; toastEl.classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2200); }
  function avatar(user, cls = "avatar") {
    if (user && user.avatar) return '<div class="' + cls + '"><img src="' + esc(user.avatar) + '" alt=""></div>';
    const ch = user && user.name ? user.name.slice(0, 1) : "?";
    return '<div class="' + cls + '">' + esc(ch) + "</div>";
  }
  function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (S.token) headers.Authorization = "Bearer " + S.token;
    return fetch("/api" + path, Object.assign({}, options, { headers })).then(async r => {
      let j = {}; try { j = await r.json(); } catch (_) {}
      if (!r.ok || j.ok === false) throw new Error(j.error || ("请求失败 (" + r.status + ")"));
      return j;
    });
  }
  const S = {
    token: localStorage.getItem("linkupToken") || "", user: JSON.parse(localStorage.getItem("linkupUser") || "null"),
    tab: "chats", ws: null, online: new Set(), config: { iceServers: [] }, friends: { friends: [], incoming: [], outgoing: [] },
    conversations: [], searchUsers: [], moments: [], activeChat: null, messages: [], msgInput: "",
    pc: null, localStream: null, remoteStream: null, currentCall: null, pendingCall: null,
    room: null, gamePending: null, typingUser: null, typingTimer: null, wsTimer: null
  };
  function saveAuth(token, user) { S.token = token; S.user = user; localStorage.setItem("linkupToken", token); localStorage.setItem("linkupUser", JSON.stringify(user)); }
  function clearAuth() { S.token = ""; S.user = null; localStorage.removeItem("linkupToken"); localStorage.removeItem("linkupUser"); if (S.ws) try { S.ws.close(); } catch (_) {} }

  // ------------------------------ Auth ------------------------------------
  function bindAuth() {
    let countdown = 0, timer = null;
    $("#sendCodeBtn").addEventListener("click", async () => {
      const phone = $("#phoneInput").value.trim();
      if (!/^\+?[0-9]{6,15}$/.test(phone)) return toast("请输入正确的手机号");
      const btn = $("#sendCodeBtn"); btn.disabled = true;
      try {
        const r = await api("/auth/send-code", { method: "POST", body: JSON.stringify({ phone }) });
        const d = $("#devCode"); d.classList.remove("hidden"); d.textContent = r.dev_code ? "开发验证码：" + r.dev_code : "验证码已发送，请查看短信";
        countdown = 60; btn.textContent = "60 秒";
        timer = setInterval(() => { countdown--; if (countdown <= 0) { clearInterval(timer); btn.disabled = false; btn.textContent = "获取验证码"; } else btn.textContent = countdown + " 秒"; }, 1000);
      } catch (e) { btn.disabled = false; toast(e.message); }
    });
    $("#loginBtn").addEventListener("click", async () => {
      const phone = $("#phoneInput").value.trim(), code = $("#codeInput").value.trim(), name = $("#nameInput").value.trim();
      if (!phone || !code) return toast("请填写手机号和验证码");
      const btn = $("#loginBtn"); btn.disabled = true;
      try {
        const r = await api("/auth/verify", { method: "POST", body: JSON.stringify({ phone, code, name }) });
        saveAuth(r.token, r.user); enterApp();
      } catch (e) { toast(e.message); btn.disabled = false; }
    });
  }

  function enterApp() {
    $("#authView").classList.add("hidden"); $("#appView").classList.remove("hidden");
    $("#topMe").innerHTML = avatar(S.user, "avatar-mini");
    loadConfig(); connectWS(); switchTab("chats");
  }
  async function loadConfig() {
    try { S.config = await api("/config"); } catch (_) {}
  }

  // --------------------------- WebSocket ----------------------------------
  function connectWS() {
    if (!S.token) return;
    clearTimeout(S.wsTimer);
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(proto + "//" + location.host + "/ws?token=" + encodeURIComponent(S.token));
    S.ws = ws;
    ws.onopen = () => { $("#onlineText").textContent = "已连接 · 实时在线"; };
    ws.onmessage = ev => { let evt; try { evt = JSON.parse(ev.data); } catch (_) { return; } handleEvent(evt); };
    ws.onclose = () => { $("#onlineText").textContent = "连接已断开，重连中…"; if (S.token) S.wsTimer = setTimeout(connectWS, 2200); };
    ws.onerror = () => {};
  }
  function wsSend(type, payload) { if (S.ws && S.ws.readyState === 1) { S.ws.send(JSON.stringify({ type, payload })); return true; } return false; }
  function handleEvent(evt) {
    const p = evt.payload || {};
    if (evt.type === "hello") { S.online = new Set(p.online || []); updateOnline(); }
    else if (evt.type === "presence:update") { if (p.online) S.online.add(p.user_id); else S.online.delete(p.user_id); updateOnline(); refreshPresenceViews(); }
    else if (evt.type === "message:new") onIncomingMessage(p);
    else if (evt.type === "typing") { if (S.activeChat && S.activeChat.id === p.from) { $("#chatStatus").textContent = p.typing ? "正在输入…" : "在线"; } }
    else if (evt.type === "call:invite") onCallInvite(p);
    else if (evt.type === "call:answer") onCallAnswer(p);
    else if (evt.type === "call:ice") onCallIce(p);
    else if (evt.type === "call:reject") { cleanupCall(); toast("对方拒绝了视频通话"); }
    else if (evt.type === "call:end") { cleanupCall(); toast("通话已结束"); }
    else if (evt.type === "game:invite") onGameInvite(p);
    else if (evt.type === "game:waiting") { S.gamePending = p.invite_id; showGame(null, "等待好友接受邀请…"); }
    else if (evt.type === "game:start" || evt.type === "game:update") { S.room = p; renderGame(); }
    else if (evt.type === "game:declined") { S.gamePending = null; closeGame(); toast("对方谢绝了游戏邀请"); }
  }
  function updateOnline() { const n = S.online.size; $("#onlineText").textContent = "实时在线 · " + (n ? n + " 人在线" : "已连接"); }
  function refreshPresenceViews() { if (S.tab === "play" || S.tab === "contacts" || S.tab === "chats") renderCurrent(); }

  // ------------------------------ Main tabs -------------------------------
  function switchTab(tab) {
    S.tab = tab;
    $$(".tabbar button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
    renderCurrent();
  }
  function renderCurrent() {
    const names = { chats: "聊天", contacts: "好友", moments: "朋友圈", play: "一起玩", me: "我的资料" };
    $("#page").innerHTML = '<div class="section-title"><h2>' + names[S.tab] + '</h2><span id="sectionMeta"></span></div><div id="tabBody"><div class="empty">加载中…</div></div>';
    if (S.tab === "chats") renderChats(); else if (S.tab === "contacts") renderContacts();
    else if (S.tab === "moments") renderMoments(); else if (S.tab === "play") renderPlay(); else renderMe();
  }
  function setBody(html) { const b = $("#tabBody"); if (b) b.innerHTML = html; }
  $$(".tabbar button").forEach(b => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  $("#topMe").addEventListener("click", () => switchTab("me"));
  $("#topMe").innerHTML = avatar(S.user, "avatar-mini");

  // ------------------------------- Chats ----------------------------------
  async function renderChats() {
    try {
      const r = await api("/conversations");
      S.conversations = r.users || [];
      const friendMap = new Map(S.friends.friends.map(f => [f.user.id, f.user]));
      let users = S.conversations.slice();
      if (!users.length) {
        const fr = await api("/friends"); S.friends = fr;
        users = fr.friends.map(f => f.user);
      }
      $("#sectionMeta").textContent = "点击好友开始聊天";
      if (!users.length) return setBody('<div class="card empty">还没有聊天对象，先去“好友”里搜索并添加好友吧。</div>');
      setBody('<div class="card">' + users.map(u => '<div class="list-row" data-chat="' + u.id + '" style="cursor:pointer">' + avatar(u) + '<div class="row-main"><b>' + (S.online.has(u.id) ? '<span class="dot-online"></span>' : '') + esc(u.name) + '</b><span>' + esc(u.phone) + '</span></div><span class="muted">›</span></div>').join("") + '</div>');
      $$("[data-chat]", $("#tabBody")).forEach(el => el.addEventListener("click", () => {
        const fid = Number(el.dataset.chat); const u = users.find(x => x.id === fid); if (u) openChat(u);
      }));
    } catch (e) { setBody('<div class="card empty">' + esc(e.message) + '</div>'); }
  }

  async function openChat(friend) {
    S.activeChat = friend; S.messages = [];
    $("#chatName").textContent = friend.name;
    $("#chatStatus").textContent = S.online.has(friend.id) ? "在线" : "离线";
    $("#chatPanel").classList.remove("hidden"); renderMessages();
    try { const r = await api("/messages/" + friend.id); S.messages = r.messages || []; renderMessages(); } catch (e) { toast(e.message); }
  }
  function renderMessages() {
    const box = $("#messages");
    if (!S.messages.length) { box.innerHTML = '<div class="empty">还没有消息，打个招呼吧。</div>'; return; }
    box.innerHTML = S.messages.map(m => {
      const mine = S.user && m.sender === S.user.id;
      return '<div class="bubble ' + (mine ? "me" : "other") + '">' + esc(m.content) + '</div>';
    }).join("");
    box.scrollTop = box.scrollHeight;
  }
  function onIncomingMessage(m) {
    if (S.activeChat && (m.sender === S.activeChat.id || m.receiver === S.activeChat.id)) {
      if (!S.messages.some(x => x.id === m.id)) S.messages.push(m);
      renderMessages();
    }
    if (m.sender !== S.user.id) toast("收到 " + (m.sender_name || "好友") + " 的新消息");
    if (S.tab === "chats") renderChats();
  }
  function sendMessage() {
    if (!S.activeChat) return;
    const input = $("#msgInput"), content = input.value.trim(); if (!content) return;
    const friend = S.activeChat;
    if (!wsSend("message:send", { to: friend.id, content, client_id: "c" + Date.now() })) {
      api("/messages/" + friend.id, { method: "POST", body: JSON.stringify({ content }) }).then(r => { S.messages.push(r.message); renderMessages(); }).catch(e => toast(e.message));
    }
    input.value = ""; input.style.height = "40px";
  }
  $("#chatBack").addEventListener("click", () => { $("#chatPanel").classList.add("hidden"); S.activeChat = null; renderCurrent(); });
  $("#msgSend").addEventListener("click", sendMessage);
  $("#msgInput").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); } });
  $("#msgInput").addEventListener("input", e => { e.target.style.height = "40px"; e.target.style.height = Math.min(90, e.target.scrollHeight) + "px"; if (S.activeChat) wsSend("typing", { to: S.activeChat.id, typing: !!e.target.value }); });

  // ------------------------------ Contacts --------------------------------
  async function renderContacts() {
    try { S.friends = await api("/friends"); } catch (e) { return setBody('<div class="card empty">' + esc(e.message) + '</div>'); }
    const f = S.friends;
    let html = '<div class="search-row"><input id="userSearch" placeholder="输入手机号或昵称搜索"><button class="btn primary" id="searchBtn">搜索</button></div><div id="searchResults"></div>';
    if (f.incoming.length) html += '<div class="card"><b>新的好友申请</b>' + f.incoming.map(x => '<div class="list-row">' + avatar(x.user) + '<div class="row-main"><b>' + esc(x.user.name) + '</b><span>' + esc(x.user.phone) + '</span></div><div class="row-action"><button class="btn primary small" data-accept="' + x.id + '">接受</button> <button class="btn ghost small" data-reject="' + x.id + '">拒绝</button></div></div>').join("") + '</div>';
    html += '<div class="card"><b>我的好友 (' + f.friends.length + ')</b>' + (f.friends.length ? f.friends.map(x => '<div class="list-row">' + avatar(x.user) + '<div class="row-main"><b>' + (S.online.has(x.user.id) ? '<span class="dot-online"></span>' : '') + esc(x.user.name) + '</b><span>' + esc(x.user.bio || x.user.phone) + '</span></div><button class="btn ghost small" data-openfriend="' + x.user.id + '">聊天</button></div>').join("") : '<div class="empty">还没有好友，搜索手机号或昵称添加吧。</div>') + '</div>';
    if (f.outgoing.length) html += '<div class="card"><b>已发送的申请</b>' + f.outgoing.map(x => '<div class="list-row">' + avatar(x.user) + '<div class="row-main"><b>' + esc(x.user.name) + '</b><span>等待对方接受</span></div></div>').join("") + '</div>';
    setBody(html);
    const friendById = id => (S.friends.friends.find(x => x.user.id === id) || {}).user;
    $("#searchBtn").addEventListener("click", doSearch); $("#userSearch").addEventListener("keydown", e => { if (e.key === "Enter") doSearch(); });
    $$("[data-accept]").forEach(b => b.addEventListener("click", async () => { try { await api("/friends/respond", { method: "POST", body: JSON.stringify({ request_id: Number(b.dataset.accept), accept: true }) }); toast("已添加好友"); renderContacts(); } catch (e) { toast(e.message); } }));
    $$("[data-reject]").forEach(b => b.addEventListener("click", async () => { try { await api("/friends/respond", { method: "POST", body: JSON.stringify({ request_id: Number(b.dataset.reject), accept: false }) }); renderContacts(); } catch (e) { toast(e.message); } }));
    $$("[data-openfriend]").forEach(b => b.addEventListener("click", () => { const u = friendById(Number(b.dataset.openfriend)); if (u) openChat(u); }));
  }
  async function doSearch() {
    const q = $("#userSearch").value.trim(); if (!q) return;
    try {
      const r = await api("/users/search?q=" + encodeURIComponent(q)); S.searchUsers = r.users || [];
      $("#searchResults").innerHTML = '<div class="card">' + (S.searchUsers.length ? S.searchUsers.map(u => '<div class="list-row">' + avatar(u) + '<div class="row-main"><b>' + esc(u.name) + '</b><span>' + esc(u.phone) + '</span></div><button class="btn primary small" data-addfriend="' + u.id + '">加好友</button></div>').join("") : '<div class="empty">没有找到用户</div>') + '</div>';
      $$("[data-addfriend]").forEach(b => b.addEventListener("click", async () => { try { await api("/friends/request", { method: "POST", body: JSON.stringify({ user_id: Number(b.dataset.addfriend) }) }); toast("好友申请已发送"); b.disabled = true; } catch (e) { toast(e.message); } }));
    } catch (e) { toast(e.message); }
  }

  // ------------------------------ Moments ---------------------------------
  let momentImageUrl = "";
  async function renderMoments() {
    try { const r = await api("/moments"); S.moments = r.moments || []; } catch (e) { return setBody('<div class="card empty">' + esc(e.message) + '</div>'); }
    let html = '<div class="card"><div class="form-field"><label>发布朋友圈</label><textarea id="momentText" placeholder="分享此刻…"></textarea></div><img id="momentPreview" class="preview hidden"><div class="search-row"><button class="btn ghost" id="pickMomentImage">添加图片</button><button class="btn primary" id="publishMoment">发布</button></div><input id="momentFile" type="file" accept="image/*" class="hidden"></div>';
    html += S.moments.map(m => '<div class="card" data-moment="' + m.id + '"><div class="moment-head">' + avatar(m.user) + '<div><div class="moment-user">' + esc(m.user.name) + '</div><div class="moment-time">' + fmtTime(m.created_at) + '</div></div></div>' + (m.content ? '<div class="moment-text">' + esc(m.content) + '</div>' : '') + (m.image ? '<img class="moment-img" src="' + esc(m.image) + '" alt="">' : '') + '<div class="moment-actions"><button class="' + (m.liked ? "liked" : "") + '" data-like="' + m.id + '">' + (m.liked ? "♥ 已赞" : "♡ 赞") + ' ' + m.likes.length + '</button><span>评论 ' + m.comments.length + '</span></div>' + (m.comments.length ? '<div class="comments">' + m.comments.map(c => '<div class="comment"><b>' + esc(c.user.name) + '：</b>' + esc(c.content) + '</div>').join("") + '</div>' : '') + '<div class="comment-box"><input data-comment-input="' + m.id + '" placeholder="写评论…"><button class="btn ghost small" data-comment="' + m.id + '">发送</button></div></div>').join("");
    setBody(html);
    $("#pickMomentImage").addEventListener("click", () => $("#momentFile").click());
    $("#momentFile").addEventListener("change", async e => {
      const file = e.target.files && e.target.files[0]; if (!file) return;
      try { momentImageUrl = await uploadImage(file); const img = $("#momentPreview"); img.src = momentImageUrl; img.classList.remove("hidden"); } catch (err) { toast(err.message); }
    });
    $("#publishMoment").addEventListener("click", async () => {
      const content = $("#momentText").value.trim(); if (!content && !momentImageUrl) return toast("请写点内容或添加图片");
      try { await api("/moments", { method: "POST", body: JSON.stringify({ content, image: momentImageUrl }) }); momentImageUrl = ""; toast("已发布"); renderMoments(); } catch (e) { toast(e.message); }
    });
    $$("[data-like]").forEach(b => b.addEventListener("click", async () => { try { await api("/moments/" + b.dataset.like + "/like", { method: "POST", body: "{}" }); renderMoments(); } catch (e) { toast(e.message); } }));
    $$("[data-comment]").forEach(b => b.addEventListener("click", async () => {
      const id = b.dataset.comment, input = document.querySelector('[data-comment-input="' + id + '"]'), content = input.value.trim(); if (!content) return;
      try { await api("/moments/" + id + "/comments", { method: "POST", body: JSON.stringify({ content }) }); renderMoments(); } catch (e) { toast(e.message); }
    }));
  }
  async function uploadImage(file) {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader(); reader.onerror = () => reject(new Error("读取图片失败")); reader.onload = () => {
        const img = new Image(); img.onerror = () => reject(new Error("图片格式不支持")); img.onload = () => {
          const max = 1200, scale = Math.min(1, max / Math.max(img.width, img.height));
          const c = document.createElement("canvas"); c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); resolve(c.toDataURL("image/jpeg", 0.82));
        }; img.src = reader.result;
      }; reader.readAsDataURL(file);
    });
    const r = await api("/upload", { method: "POST", body: JSON.stringify({ data_url: dataUrl }) }); return r.url;
  }

  // ------------------------------ Play + Games ----------------------------
  async function renderPlay() {
    try { S.friends = await api("/friends"); } catch (_) {}
    setBody('<div class="card"><b>联机井字棋</b><p class="muted">邀请在线好友下一盘井字棋。好友需要保持 LinkUp 打开。</p>' + (S.friends.friends.length ? S.friends.friends.map(x => '<div class="list-row">' + avatar(x.user) + '<div class="row-main"><b>' + (S.online.has(x.user.id) ? '<span class="dot-online"></span>在线' : '离线') + ' · ' + esc(x.user.name) + '</b><span>' + esc(x.user.phone) + '</span></div><button class="btn primary small" data-invite-game="' + x.user.id + '">邀请</button></div>').join("") : '<div class="empty">先添加好友后才能联机。</div>') + '</div>');
    $$("[data-invite-game]").forEach(b => b.addEventListener("click", () => {
      const id = Number(b.dataset.inviteGame); const invite = "g" + Date.now() + Math.random().toString(36).slice(2, 6);
      if (!wsSend("game:invite", { to: id, invite_id: invite, game: "tictactoe" })) return toast("实时连接尚未就绪");
      S.gamePending = invite; showGame(null, "等待好友接受邀请…");
    }));
  }
  function onGameInvite(p) {
    const f = (S.friends.friends.find(x => x.user.id === p.from) || {}).user;
    const ok = confirm((f ? f.name : "好友") + " 邀请你玩井字棋，接受吗？");
    if (ok) { wsSend("game:accept", { invite_id: p.invite_id }); }
    else wsSend("game:decline", { invite_id: p.invite_id });
  }
  function showGame(room, statusText) {
    $("#gameModal").classList.remove("hidden");
    $("#gameStatus").textContent = statusText || "联机井字棋";
    $("#gameBoard").innerHTML = room ? (room.board || []).map((v, i) => '<button class="game-cell" data-cell="' + i + '">' + esc(v) + '</button>').join("") : "";
  }
  function renderGame() {
    const r = S.room; if (!r) return;
    const meIsX = r.players[0] === S.user.id, myTurn = r.turn === S.user.id;
    const f = (S.friends.friends.find(x => x.user.id === (r.players[0] === S.user.id ? r.players[1] : r.players[0])) || {}).user;
    const status = r.status === "finished" ? (r.winner === "draw" ? "平局！" : ((r.winner === "X") === meIsX ? "你赢了！" : "对方赢了")) : (myTurn ? "轮到你落子（" + (meIsX ? "X" : "O") + "）" : "等待 " + (f ? f.name : "对方") + " 落子…");
    showGame(r, status + " · 你是 " + (meIsX ? "X" : "O"));
    $$("#gameBoard [data-cell]").forEach(b => b.addEventListener("click", () => { if (r.status === "active" && myTurn) wsSend("game:move", { invite_id: r.invite_id, index: Number(b.dataset.cell) }); }));
  }
  function closeGame() { $("#gameModal").classList.add("hidden"); S.room = null; S.gamePending = null; }
  $("#gameClose").addEventListener("click", closeGame);

  // ------------------------------ Video calls -----------------------------
  async function ensureMedia() {
    if (S.localStream) return S.localStream;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("当前环境不支持摄像头/麦克风，请使用 HTTPS 或 localhost");
    S.localStream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
    $("#localVideo").srcObject = S.localStream; return S.localStream;
  }
  function createPeer() {
    if (S.pc) try { S.pc.close(); } catch (_) {}
    const pc = new RTCPeerConnection({ iceServers: S.config.iceServers && S.config.iceServers.length ? S.config.iceServers : [{ urls: "stun:stun.l.google.com:19302" }] });
    S.pc = pc;
    pc.onicecandidate = e => { if (e.candidate && S.currentCall) wsSend("call:ice", { to: S.currentCall.friendId, call_id: S.currentCall.id, candidate: e.candidate }); };
    pc.ontrack = e => { S.remoteStream = e.streams[0]; $("#remoteVideo").srcObject = e.streams[0]; };
    pc.onconnectionstatechange = () => { if (pc.connectionState === "connected") $("#remoteLabel").textContent = "通话中"; else if (["failed","disconnected"].includes(pc.connectionState)) $("#remoteLabel").textContent = "连接不稳定…"; };
    return pc;
  }
  async function startCall(friend) {
    if (S.currentCall) return toast("已有通话进行中");
    try {
      const callId = "call" + Date.now(), stream = await ensureMedia();
      S.currentCall = { id: callId, friendId: friend.id, role: "caller", friendName: friend.name };
      const pc = createPeer(); stream.getTracks().forEach(t => pc.addTrack(t, stream));
      const offer = await pc.createOffer(); await pc.setLocalDescription(offer);
      if (!wsSend("call:invite", { to: friend.id, call_id: callId, sdp: offer })) throw new Error("实时连接未就绪");
      $("#remoteLabel").textContent = "正在呼叫 " + friend.name + "…"; $("#remoteVideo").srcObject = null; $("#callModal").classList.remove("hidden");
    } catch (e) { cleanupCall(); toast(e.message); }
  }
  function onCallInvite(p) {
    if (S.currentCall || S.pendingCall) { wsSend("call:reject", { to: p.from, call_id: p.call_id }); return; }
    S.pendingCall = p;
    const f = (S.friends.friends.find(x => x.user.id === p.from) || {}).user;
    $("#incomingCallTitle").textContent = (f ? f.name : "好友") + " 的视频来电";
    $("#incomingCall").classList.remove("hidden");
  }
  async function acceptCall() {
    const p = S.pendingCall; if (!p) return; $("#incomingCall").classList.add("hidden");
    try {
      const stream = await ensureMedia(); S.pendingCall = null;
      S.currentCall = { id: p.call_id, friendId: p.from, role: "callee" };
      const pc = createPeer(); stream.getTracks().forEach(t => pc.addTrack(t, stream));
      await pc.setRemoteDescription(p.sdp); const answer = await pc.createAnswer(); await pc.setLocalDescription(answer);
      wsSend("call:answer", { to: p.from, call_id: p.call_id, sdp: answer });
      $("#remoteLabel").textContent = "正在接通…"; $("#callModal").classList.remove("hidden");
    } catch (e) { wsSend("call:reject", { to: p.from, call_id: p.call_id }); cleanupCall(); toast(e.message); }
  }
  async function onCallAnswer(p) {
    if (!S.pc || !S.currentCall || S.currentCall.id !== p.call_id) return;
    try { await S.pc.setRemoteDescription(p.sdp); $("#remoteLabel").textContent = "正在接通…"; } catch (e) { toast("视频协商失败"); cleanupCall(); }
  }
  async function onCallIce(p) {
    if (!S.pc || !S.currentCall || S.currentCall.id !== p.call_id || !p.candidate) return;
    try { await S.pc.addIceCandidate(p.candidate); } catch (_) {}
  }
  function cleanupCall() {
    if (S.pc) try { S.pc.close(); } catch (_) {} S.pc = null; S.currentCall = null; S.pendingCall = null;
    if (S.localStream) S.localStream.getTracks().forEach(t => t.stop()); S.localStream = null;
    S.remoteStream = null; $("#localVideo").srcObject = null; $("#remoteVideo").srcObject = null;
    $("#callModal").classList.add("hidden"); $("#incomingCall").classList.add("hidden");
  }
  $("#videoBtn").addEventListener("click", () => { if (S.activeChat) startCall(S.activeChat); });
  $("#callAccept").addEventListener("click", acceptCall);
  $("#callReject").addEventListener("click", () => { if (S.pendingCall) wsSend("call:reject", { to: S.pendingCall.from, call_id: S.pendingCall.call_id }); S.pendingCall = null; $("#incomingCall").classList.add("hidden"); });
  $("#callHangup").addEventListener("click", () => { if (S.currentCall) wsSend(S.currentCall.role === "caller" && !S.remoteStream ? "call:end" : "call:end", { to: S.currentCall.friendId, call_id: S.currentCall.id }); cleanupCall(); });

  // ------------------------------ Me --------------------------------------
  let avatarUrl = "";
  function renderMe() {
    const u = S.user || {};
    avatarUrl = u.avatar || "";
    setBody('<div class="card"><div style="display:flex;align-items:center;gap:12px;margin-bottom:12px">' + avatar(u) + '<div><b style="font-size:17px">' + esc(u.name) + '</b><div class="muted" style="font-size:12px">' + esc(u.phone) + '</div></div></div><div class="form-field"><label>昵称</label><input id="meName" maxlength="24" value="' + esc(u.name) + '"></div><div class="form-field"><label>个性签名</label><textarea id="meBio" maxlength="120" placeholder="介绍一下自己…">' + esc(u.bio || "") + '</textarea></div><div class="search-row"><button class="btn ghost" id="pickAvatar">更换头像</button><button class="btn primary" id="saveMe">保存资料</button></div><input id="avatarFile" type="file" accept="image/*" class="hidden"></div><div class="card"><b>关于 LinkUp MVP</b><p class="muted" style="font-size:12px">服务器：' + esc(location.host) + '<br>当前在线：' + S.online.size + ' 人。开发阶段验证码由服务器生成，正式运营前请配置短信服务商与 HTTPS。</p><button class="btn ghost" id="logoutBtn">退出登录</button></div>');
    $("#pickAvatar").addEventListener("click", () => $("#avatarFile").click());
    $("#avatarFile").addEventListener("change", async e => { const f = e.target.files[0]; if (!f) return; try { avatarUrl = await uploadImage(f); toast("头像已上传，点击保存资料"); } catch (err) { toast(err.message); } });
    $("#saveMe").addEventListener("click", async () => { try { const r = await api("/me", { method: "PUT", body: JSON.stringify({ name: $("#meName").value.trim(), bio: $("#meBio").value.trim(), avatar: avatarUrl }) }); S.user = r.user; localStorage.setItem("linkupUser", JSON.stringify(S.user)); $("#topMe").innerHTML = avatar(S.user, "avatar-mini"); toast("资料已保存"); } catch (e) { toast(e.message); } });
    $("#logoutBtn").addEventListener("click", () => { if (!confirm("确定退出登录吗？")) return; cleanupCall(); closeGame(); clearAuth(); location.reload(); });
  }

  // ------------------------------ Boot ------------------------------------
  bindAuth();
  api("/config").then(c => { S.config = c; }).catch(() => {}).finally(async () => {
    if (S.token) {
      try { const r = await api("/me"); S.user = r.user; enterApp(); }
      catch (_) { clearAuth(); }
    }
  });
})();
