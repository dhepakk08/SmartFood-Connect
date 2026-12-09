// Smart Food Connect - Shared Authentication, Formatting, Navigation & Visual Helpers
const API_BASE = '/api';

async function checkAuthSession() {
  try {
    const res = await fetch(`${API_BASE}/auth/current_user`);
    return await res.json();
  } catch (err) {
    console.error("Auth check failed:", err);
    return { authenticated: false };
  }
}

async function logoutUser() {
  try {
    await fetch(`${API_BASE}/auth/logout`, { method: 'POST' });
    window.location.href = '/login.html';
  } catch (err) {
    showNotificationToast("Logout failed: " + err.message, "error");
  }
}

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatCategoryLabel(cat) {
  const map = {
    human_edible: 'Human-Edible Food',
    suitable_non_human: 'Animal Feed Grade',
    organic_residuals: 'Organic Residuals',
    used_cooking_oil: 'Used Cooking Oil'
  };
  return map[cat] || (cat ? cat.replace(/_/g, ' ') : 'General');
}

function formatRoleLabel(role) {
  const map = {
    restaurant: 'Restaurant',
    bulk_provider: 'Bulk Provider',
    ngo_shelter: 'NGO / Shelter',
    secondary_buyer: 'Secondary Buyer',
    driver: 'Delivery Driver',
    admin: 'Administrator'
  };
  return map[role] || role;
}

function getStatusBadgeClass(status) {
  if (['Available', 'Completed', 'EARNED', 'Verified'].includes(status)) return 'badge-green';
  if (['Requested', 'Driver Needed', 'Driver Assigned', 'Ready for Pickup', 'Picked Up', 'Partially Reserved', 'Assigned', 'In Transit', 'PENDING'].includes(status)) return 'badge-yellow';
  if (['Rejected', 'Cancelled', 'Expired'].includes(status)) return 'badge-red';
  return 'badge-gray';
}

function renderStatusBadge(status) {
  const cls = getStatusBadgeClass(status);
  const isActive = ['Requested', 'Driver Needed', 'Driver Assigned', 'Ready for Pickup', 'Picked Up', 'Assigned', 'In Transit', 'Available'].includes(status);
  const dotHtml = isActive ? `<span class="status-dot status-dot-pulse" aria-hidden="true"></span>` : '';
  return `<span class="badge ${cls}">${dotHtml}${escapeHtml(status)}</span>`;
}

function renderStepProgress(status, collectionType = 'Delivery') {
  if (['Rejected', 'Cancelled'].includes(status)) {
    return `<div class="step-track" title="${escapeHtml(status)}"><div class="step-seg cancelled"></div><div class="step-seg"></div><div class="step-seg"></div></div>`;
  }
  const steps = collectionType === 'Self-Pickup'
    ? ['Requested', 'Ready for Pickup', 'Completed']
    : ['Requested', 'Driver Needed', 'Driver Assigned', 'Picked Up', 'Completed'];

  const idx = steps.indexOf(status);
  return `<div class="step-track" title="Progress: ${escapeHtml(status)}">${steps.map((s, i) => {
    if (status === 'Completed' || i < idx) return '<div class="step-seg done"></div>';
    if (i === idx) return '<div class="step-seg active"></div>';
    return '<div class="step-seg"></div>';
  }).join('')}</div>`;
}

function animateValue(el, targetValue, prefix = '', suffix = '', decimals = 0) {
  if (!el) return;
  const end = Number(targetValue);
  if (Number.isNaN(end)) {
    el.innerText = `${prefix}${targetValue}${suffix}`;
    return;
  }
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    el.innerText = `${prefix}${end.toFixed(decimals)}${suffix}`;
    return;
  }

  const duration = 420;
  const startTime = performance.now();
  function tick(now) {
    const progress = Math.min((now - startTime) / duration, 1);
    const eased = 1 - Math.pow(1 - progress, 3);
    const current = end * eased;
    el.innerText = `${prefix}${current.toFixed(decimals)}${suffix}`;
    if (progress < 1) {
      requestAnimationFrame(tick);
    } else {
      el.innerText = `${prefix}${end.toFixed(decimals)}${suffix}`;
    }
  }
  requestAnimationFrame(tick);
}

function showNotificationToast(msg, type = "success") {
  const existing = document.getElementById('sfc-toast');
  if (existing) existing.remove();

  const toast = document.createElement("div");
  toast.id = 'sfc-toast';
  toast.setAttribute('role', 'status');
  toast.innerText = msg;
  toast.style.position = "fixed";
  toast.style.bottom = "20px";
  toast.style.right = "20px";
  toast.style.padding = "10px 16px";
  toast.style.borderRadius = "6px";
  toast.style.color = "#FFFFFF";
  toast.style.fontWeight = "600";
  toast.style.fontSize = "0.84rem";
  toast.style.zIndex = "99999";
  toast.style.border = type === "success" ? "1px solid #245832" : "1px solid #8D291E";
  toast.style.boxShadow = "0 2px 6px rgba(30, 36, 30, 0.14)";
  toast.style.backgroundColor = type === "success" ? "#2E6F40" : "#A93226";

  document.body.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 4000);
}

function toggleMobileSidebar(forceClose = false) {
  const sidebar = document.querySelector('.sidebar');
  const backdrop = document.getElementById('sidebar-backdrop');
  if (!sidebar) return;
  if (forceClose) {
    sidebar.classList.remove('open');
    if (backdrop) backdrop.classList.remove('open');
    return;
  }
  sidebar.classList.toggle('open');
  if (backdrop) backdrop.classList.toggle('open');
}

async function initNotificationsWidget(unreadCount = 0) {
  const btn = document.getElementById('notif-btn');
  const popover = document.getElementById('notif-popover');
  const dot = document.getElementById('notif-dot');
  if (!btn || !popover) return;

  if (dot) {
    if (unreadCount > 0) {
      dot.innerText = unreadCount > 9 ? '9+' : String(unreadCount);
      dot.style.display = 'inline-flex';
    } else {
      dot.style.display = 'none';
    }
  }

  btn.onclick = async (e) => {
    e.stopPropagation();
    const isOpening = !popover.classList.contains('open');
    popover.classList.toggle('open');
    if (isOpening) {
      await loadNotificationsPopover();
    }
  };

  document.addEventListener('click', (e) => {
    if (!popover.contains(e.target) && e.target !== btn) {
      popover.classList.remove('open');
    }
  });
}

async function loadNotificationsPopover() {
  const listEl = document.getElementById('notif-list');
  if (!listEl) return;
  listEl.innerHTML = '<div style="padding: 1rem; text-align: center; color: var(--text-muted); font-size: 0.82rem;">Loading notifications...</div>';

  try {
    const res = await fetch(`${API_BASE}/notifications`);
    const data = await res.json();
    const notes = data.notifications || [];

    if (notes.length === 0) {
      listEl.innerHTML = '<div style="padding: 1.25rem; text-align: center; color: var(--text-muted); font-size: 0.82rem;">No notifications yet.</div>';
      return;
    }

    listEl.innerHTML = notes.slice(0, 10).map(n => `
      <div class="notif-item ${n.is_read ? '' : 'unread'}">
        <div class="notif-item-title">${escapeHtml(n.title)}</div>
        <div class="notif-item-msg">${escapeHtml(n.message)}</div>
      </div>
    `).join('');
  } catch (err) {
    listEl.innerHTML = '<div style="padding: 1rem; text-align: center; color: #A93226; font-size: 0.82rem;">Failed to load notifications.</div>';
  }
}

async function markAllNotificationsRead() {
  try {
    await fetch(`${API_BASE}/notifications/mark_read`, { method: 'POST' });
    const dot = document.getElementById('notif-dot');
    if (dot) dot.style.display = 'none';
    await loadNotificationsPopover();
  } catch (err) {
    showNotificationToast('Could not mark notifications read.', 'error');
  }
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    document.querySelectorAll('.modal.active').forEach(m => m.classList.remove('active'));
    toggleMobileSidebar(true);
  }
});
