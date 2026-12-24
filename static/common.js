/* Shared LearnIt Shell: Header, Mobile Nav, Theme/Dark Mode, Color Picker & Auth Modal */

window.currentUser = null;
let _authMode = 'login';

function escapeHtml(s) {
  return String(s || '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
}

function setDominantColor(hex) {
  document.documentElement.style.setProperty('--dominant', hex);
  const picker = document.getElementById('dominant-picker');
  if (picker) picker.value = hex;
  localStorage.setItem('learnit_dominant', hex);
}

function applyDarkUI(isDark) {
  document.documentElement.classList.toggle('dark-ui', isDark);
  if (document.body) {
    document.body.classList.toggle('dark-ui', isDark);
  }
  const btn = document.getElementById('dark-ui-btn');
  if (btn) btn.textContent = isDark ? '☀ Light' : '🌙 Dark';
  localStorage.setItem('learnit_dark_ui', isDark ? '1' : '0');
}

function toggleDarkUI() {
  const isDark = !document.documentElement.classList.contains('dark-ui');
  applyDarkUI(isDark);
}

function renderSharedShell(activePage) {
  const headerHost = document.getElementById('site-header');
  if (headerHost) {
    const linkCls = (p) =>
      activePage === p
        ? 'nav-pill active-nav px-3.5 py-1.5 rounded-[10px] border-2 border-black nb-btn-accent transition'
        : 'nav-pill px-3.5 py-1.5 rounded-[10px] border-2 border-transparent hover:border-black transition';

    headerHost.innerHTML = `
      <div id="scroll-progress"></div>
      <header class="fixed top-0 left-0 right-0 z-40 h-20 dominant-bg border-b-2 border-black">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 h-full flex items-center justify-between gap-4">
          <a href="/" class="flex items-center gap-3 group no-underline text-inherit">
            <div class="w-10 h-10 bg-black flex items-center justify-center rounded-[10px] border-2 border-black group-hover:rotate-6 transition-transform">
              <svg class="w-6 h-6" style="color: var(--dominant);" fill="currentColor" viewBox="0 0 24 24">
                <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
              </svg>
            </div>
            <span class="font-display text-2xl font-extrabold tracking-tighter">LearnIt</span>
          </a>

          <nav class="hidden md:flex items-center gap-2 font-bold text-sm">
            <a href="/" class="${linkCls('home')}">Home</a>
            <a href="/features" class="${linkCls('features')}">Features</a>
            <a href="/how-it-works" class="${linkCls('how-it-works')}">How It Works</a>
            <a href="/courses" class="${linkCls('courses')}">My Courses</a>
          </nav>

          <div class="flex items-center gap-2">
            <div class="hidden sm:flex items-center gap-1.5 px-2.5 py-1.5 nb-btn nb-btn-white">
              <button type="button" onclick="setDominantColor('#ffe17c')" class="w-4 h-4 rounded-full border border-black cursor-pointer" style="background:#ffe17c" title="Amber Yellow"></button>
              <button type="button" onclick="setDominantColor('#a7f3d0')" class="w-4 h-4 rounded-full border border-black cursor-pointer" style="background:#a7f3d0" title="Mint"></button>
              <button type="button" onclick="setDominantColor('#bae6fd')" class="w-4 h-4 rounded-full border border-black cursor-pointer" style="background:#bae6fd" title="Sky"></button>
              <button type="button" onclick="setDominantColor('#ddd6fe')" class="w-4 h-4 rounded-full border border-black cursor-pointer" style="background:#ddd6fe" title="Lavender"></button>
              <input id="dominant-picker" type="color" value="#ffe17c" oninput="setDominantColor(this.value)" class="w-5 h-5 border border-black rounded cursor-pointer bg-transparent p-0 ml-0.5" title="Custom Color" />
            </div>

            <button type="button" id="dark-ui-btn" onclick="toggleDarkUI()" class="nb-btn nb-btn-white px-3 py-2 text-xs font-bold cursor-pointer" title="Toggle Dark Mode">
              🌙 Dark
            </button>

            <div id="auth-controls" class="flex items-center gap-2">
              <button type="button" onclick="openAuthModal('login')" class="nb-btn nb-btn-black px-3.5 py-2 text-xs sm:text-sm font-bold cursor-pointer">
                Sign In
              </button>
            </div>
          </div>
        </div>
      </header>

      <nav class="mobile-nav md:hidden fixed top-20 left-0 right-0 z-30 dominant-bg border-b-2 border-black px-3 py-2 flex items-center gap-2 overflow-x-auto text-xs font-bold">
        <a href="/" class="shrink-0 ${linkCls('home')}">Home</a>
        <a href="/features" class="shrink-0 ${linkCls('features')}">Features</a>
        <a href="/how-it-works" class="shrink-0 ${linkCls('how-it-works')}">How It Works</a>
        <a href="/courses" class="shrink-0 ${linkCls('courses')}">My Courses</a>
      </nav>

      <!-- AUTH MODAL -->
      <div id="auth-modal" class="hidden fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
        <div class="modal-pop max-w-md w-full surface-card border-2 border-black rounded-2xl shadow-hard-12 p-6 space-y-5">
          <div class="flex items-center justify-between">
            <div>
              <span class="text-xs font-bold uppercase text-muted">100% Free Account</span>
              <h3 id="auth-modal-title" class="font-display text-2xl font-extrabold">Welcome back</h3>
            </div>
            <button type="button" onclick="closeAuthModal()" class="text-2xl font-bold cursor-pointer">&times;</button>
          </div>
          <div class="grid grid-cols-2 gap-2 p-1 muted-card border-2 border-black rounded-xl">
            <button type="button" id="auth-tab-login" onclick="switchAuthMode('login')" class="py-2 text-xs font-bold rounded-[8px] nb-btn-accent cursor-pointer">Sign In</button>
            <button type="button" id="auth-tab-register" onclick="switchAuthMode('register')" class="py-2 text-xs font-bold rounded-[8px] cursor-pointer">Create Account</button>
          </div>
          <form onsubmit="handleAuthSubmit(event)" class="space-y-3">
            <div id="auth-name-wrap" class="hidden space-y-1">
              <label class="text-xs font-bold uppercase text-muted">Full Name</label>
              <input id="auth-name" type="text" placeholder="Alex Rivera" class="w-full border-2 border-black rounded-[10px] px-3.5 py-2.5 text-sm font-medium focus:outline-none" />
            </div>
            <div class="space-y-1">
              <label class="text-xs font-bold uppercase text-muted">Email</label>
              <input id="auth-email" type="email" required placeholder="you@example.com" class="w-full border-2 border-black rounded-[10px] px-3.5 py-2.5 text-sm font-medium focus:outline-none" />
            </div>
            <div class="space-y-1">
              <label class="text-xs font-bold uppercase text-muted">Password</label>
              <input id="auth-password" type="password" required minlength="6" placeholder="••••••••" class="w-full border-2 border-black rounded-[10px] px-3.5 py-2.5 text-sm font-medium focus:outline-none" />
            </div>
            <p id="auth-error" class="hidden text-red-500 text-xs font-bold"></p>
            <button id="auth-submit-btn" type="submit" class="w-full nb-btn nb-btn-black py-3 text-sm font-bold cursor-pointer">
              Sign In →
            </button>
          </form>
        </div>
      </div>
    `;
  }

  applyDarkUI(localStorage.getItem('learnit_dark_ui') === '1');
  setDominantColor(localStorage.getItem('learnit_dominant') || '#ffe17c');

  window.addEventListener(
    'scroll',
    () => {
      const bar = document.getElementById('scroll-progress');
      if (!bar) return;
      const h = document.documentElement;
      const pct = (h.scrollTop / (h.scrollHeight - h.clientHeight || 1)) * 100;
      bar.style.width = `${pct}%`;
    },
    { passive: true }
  );

  loadAuthUser();
}

function renderSharedFooter() {
  const footerHost = document.getElementById('site-footer');
  if (!footerHost) return;
  footerHost.innerHTML = `
    <footer class="bg-[#171e19] text-white py-12 border-t-2 border-black">
      <div class="max-w-7xl mx-auto px-4 sm:px-6 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-8">
        <div class="space-y-3">
          <span class="font-display text-2xl font-extrabold" style="color: var(--dominant);">LearnIt</span>
          <p class="text-xs text-[#b7c6c2]">Open-access AI course builder. 100% free for everyone.</p>
        </div>
        <div class="space-y-2 text-sm">
          <p class="font-bold" style="color: var(--dominant);">Pages</p>
          <p><a href="/" class="text-[#b7c6c2] hover:underline">Home</a></p>
          <p><a href="/features" class="text-[#b7c6c2] hover:underline">Features</a></p>
          <p><a href="/how-it-works" class="text-[#b7c6c2] hover:underline">How It Works</a></p>
          <p><a href="/courses" class="text-[#b7c6c2] hover:underline">My Courses</a></p>
        </div>
        <div class="space-y-2 text-sm">
          <p class="font-bold" style="color: var(--dominant);">Resources</p>
          <p class="text-[#b7c6c2]">Study Schedules</p>
          <p class="text-[#b7c6c2]">Timestamp Notes</p>
          <p class="text-[#b7c6c2]">Playlist Paths</p>
        </div>
        <div class="space-y-3">
          <p class="font-bold text-sm" style="color: var(--dominant);">Community</p>
          <div class="flex gap-2">
            <a href="https://github.com/shaikjalil-git/learnit" target="_blank" rel="noopener" class="w-10 h-10 bg-[#272727] border-2 border-gray-500 hover:text-black rounded-[8px] flex items-center justify-center font-bold text-xs transition" onmouseover="this.style.background=getComputedStyle(document.documentElement).getPropertyValue('--dominant')" onmouseout="this.style.background='#272727'">GH</a>
          </div>
        </div>
      </div>
    </footer>
  `;
}

async function loadAuthUser() {
  try {
    const res = await fetch('/api/auth/me');
    const data = await res.json();
    window.currentUser = data.user || null;
  } catch {
    window.currentUser = null;
  }
  renderAuthControls();
}

function renderAuthControls() {
  const el = document.getElementById('auth-controls');
  if (!el) return;
  if (window.currentUser) {
    el.innerHTML = `
      <span class="hidden sm:inline-flex items-center gap-1.5 nb-btn nb-btn-accent px-3 py-1.5 text-xs font-bold">
        👤 ${escapeHtml(window.currentUser.name)}
      </span>
      <button type="button" onclick="handleLogout()" class="nb-btn nb-btn-white px-3 py-2 text-xs font-bold cursor-pointer">
        Sign Out
      </button>
    `;
  } else {
    el.innerHTML = `
      <button type="button" onclick="openAuthModal('login')" class="nb-btn nb-btn-white px-3 py-2 text-xs font-bold cursor-pointer">
        Sign In
      </button>
      <button type="button" onclick="openAuthModal('register')" class="hidden sm:inline-block nb-btn nb-btn-black px-3.5 py-2 text-xs font-bold cursor-pointer">
        Sign Up
      </button>
    `;
  }
}

function openAuthModal(mode = 'login') {
  switchAuthMode(mode);
  document.getElementById('auth-error').classList.add('hidden');
  document.getElementById('auth-modal').classList.remove('hidden');
}

function closeAuthModal() {
  document.getElementById('auth-modal').classList.add('hidden');
}

function switchAuthMode(mode) {
  _authMode = mode;
  const isReg = mode === 'register';
  document.getElementById('auth-modal-title').textContent = isReg ? 'Create free account' : 'Welcome back';
  document.getElementById('auth-name-wrap').classList.toggle('hidden', !isReg);
  document.getElementById('auth-name').required = isReg;
  document.getElementById('auth-submit-btn').textContent = isReg ? 'Create Account →' : 'Sign In →';
  document.getElementById('auth-tab-login').classList.toggle('nb-btn-accent', !isReg);
  document.getElementById('auth-tab-register').classList.toggle('nb-btn-accent', isReg);
}

async function handleAuthSubmit(e) {
  e.preventDefault();
  const errEl = document.getElementById('auth-error');
  const btn = document.getElementById('auth-submit-btn');
  errEl.classList.add('hidden');
  btn.disabled = true;

  const endpoint = _authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
  const payload = {
    email: document.getElementById('auth-email').value.trim(),
    password: document.getElementById('auth-password').value,
  };
  if (_authMode === 'register') {
    payload.name = document.getElementById('auth-name').value.trim();
  }

  try {
    const res = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Authentication failed');
    window.currentUser = data.user;
    renderAuthControls();
    closeAuthModal();
    if (typeof window.onAuthChanged === 'function') window.onAuthChanged();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove('hidden');
  } finally {
    btn.disabled = false;
    btn.textContent = _authMode === 'register' ? 'Create Account →' : 'Sign In →';
  }
}

async function handleLogout() {
  await fetch('/api/auth/logout', { method: 'POST' });
  window.currentUser = null;
  renderAuthControls();
  if (typeof window.onAuthChanged === 'function') window.onAuthChanged();
}

function buildCourseCardHtml(c, highlight = false) {
  const done = c.done_count ?? ((c.progress?.completed_lessons?.length || 0) + (c.progress?.skipped_lessons?.length || 0));
  const total = c.total_lessons ?? 0;
  const pct = c.mastery_pct ?? (total ? Math.round((done / total) * 100) : 0);
  const isHalfDone = pct > 0 && pct < 100;
  const isCompleted = total > 0 && pct === 100;
  const badgeText = isCompleted ? 'Completed' : isHalfDone ? `${pct}% Done` : c.duration_label;

  return `
    <div class="surface-card border-2 border-black rounded-2xl ${highlight ? 'shadow-hard-8' : 'shadow-hard-4'} overflow-hidden flex flex-col card-lift group">
      <div class="relative aspect-video border-b-2 border-black bg-black overflow-hidden">
        <img src="${c.thumbnail_url}" alt="${escapeHtml(c.title)}" class="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300" />
        <span class="absolute top-2 left-2 px-2.5 py-0.5 rounded-full border-2 border-black text-[10px] font-bold uppercase ${isCompleted ? 'bg-emerald-500 text-white' : isHalfDone ? 'nb-btn-accent' : 'surface-card'}">
          ${isCompleted ? '✓ Mastered' : isHalfDone ? 'In Progress' : 'Not Started'}
        </span>
        <span class="absolute bottom-2 right-2 bg-black text-white px-2 py-0.5 rounded-[6px] text-xs font-mono font-bold">${badgeText}</span>
      </div>
      <div class="p-5 flex-1 flex flex-col justify-between space-y-4">
        <div class="space-y-2">
          <p class="text-xs font-bold uppercase text-muted">${escapeHtml(c.channel)}</p>
          <h3 class="font-display text-xl font-extrabold line-clamp-2">${escapeHtml(c.title)}</h3>
          <div class="muted-card border-2 border-black rounded-[10px] p-2.5 space-y-1.5">
            <div class="flex items-center justify-between text-[11px] font-bold">
              <span>${c.total_modules ? `${c.total_modules} Modules • ` : ''}${total ? `${done}/${total} parts` : `${done} done`}</span>
              <span>${pct}%</span>
            </div>
            <div class="w-full h-2.5 surface-card border border-black rounded-full overflow-hidden">
              <div class="h-full transition-all duration-500" style="width:${pct}%; background: ${isCompleted ? '#10b981' : 'var(--dominant)'};"></div>
            </div>
          </div>
        </div>
        <div class="flex items-center justify-between pt-3 border-t-2 border-black/10">
          <a href="/player?id=${encodeURIComponent(c.id)}" onclick="localStorage.setItem('learnit_recent_course', '${escapeHtml(c.id)}')" class="nb-btn nb-btn-accent px-4 py-2 text-xs font-bold no-underline">
            ${isHalfDone ? 'Resume Course' : isCompleted ? 'Review Course' : 'Open Course'} →
          </a>
          <button type="button" onclick="deleteCourseAndRefresh('${escapeHtml(c.id)}')" class="text-xs font-bold text-red-500 hover:underline cursor-pointer">Delete</button>
        </div>
      </div>
    </div>
  `;
}

function cacheCourseLocally(course) {
  if (!course || !course.id) return;
  try {
    localStorage.setItem(`learnit_course_cache_${course.id}`, JSON.stringify(course));
    const idx = JSON.parse(localStorage.getItem('learnit_local_course_ids') || '[]');
    if (!idx.includes(course.id)) {
      idx.unshift(course.id);
      localStorage.setItem('learnit_local_course_ids', JSON.stringify(idx.slice(0, 20)));
    }
  } catch {
    // Ignore storage quota errors
  }
}

function getCachedCourseLocally(id) {
  if (!id) return null;
  try {
    const raw = localStorage.getItem(`learnit_course_cache_${id}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function removeCachedCourseLocally(id) {
  if (!id) return;
  try {
    localStorage.removeItem(`learnit_course_cache_${id}`);
    const idx = JSON.parse(localStorage.getItem('learnit_local_course_ids') || '[]').filter((x) => x !== id);
    localStorage.setItem('learnit_local_course_ids', JSON.stringify(idx));
  } catch {}
}

function getAllCachedCoursesLocally() {
  try {
    const ids = JSON.parse(localStorage.getItem('learnit_local_course_ids') || '[]');
    const items = [];
    ids.forEach((id) => {
      const c = getCachedCourseLocally(id);
      if (c && c.id && c.id !== 'python-full-course-free') items.push(c);
    });
    return items;
  } catch {
    return [];
  }
}

async function syncMissingLocalCourses(serverCourses) {
  const localItems = getAllCachedCoursesLocally();
  if (!localItems.length) return serverCourses || [];
  const serverIds = new Set((serverCourses || []).map((c) => c.id));
  const missing = localItems.filter((c) => !serverIds.has(c.id));
  if (!missing.length) return serverCourses || [];
  try {
    const res = await fetch('/api/courses/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ courses: missing }),
    });
    if (res.ok) {
      const data = await res.json();
      return data.courses || serverCourses || [];
    }
  } catch {}
  return serverCourses || [];
}

async function deleteCourseAndRefresh(id) {
  await fetch(`/api/courses/${id}`, { method: 'DELETE' });
  removeCachedCourseLocally(id);
  if (localStorage.getItem('learnit_recent_course') === id) {
    localStorage.removeItem('learnit_recent_course');
  }
  if (typeof window.refreshCoursesView === 'function') {
    window.refreshCoursesView();
  }
}

/* Shared inline anti-flash initializer helper used in <head> */
