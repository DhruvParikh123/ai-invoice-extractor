// Common Utilities & Notification Center Controller
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// CSRF token retrieval helper
function getCookie(name) {
  let cookieValue = null;
  if (document.cookie && document.cookie !== '') {
    const cookies = document.cookie.split(';');
    for (let i = 0; i < cookies.length; i++) {
      const cookie = cookies[i].trim();
      if (cookie.substring(0, name.length + 1) === (name + '=')) {
        cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
        break;
      }
    }
  }
  return cookieValue;
}

  // ==========================================
  // FLASH MESSAGES & TOAST NOTIFICATION ENGINE
  // ==========================================

  function dismissMessage(el) {
    if (!el) return;
    const alertEl = el.closest ? (el.closest('.app-message-alert') || el.closest('.alert') || el.closest('.platform-panel') || el) : el;
    if (!alertEl || alertEl.classList.contains('is-dismissing')) return;

    alertEl.classList.add('is-dismissing');

    // Clear auto-dismiss timer if present
    if (alertEl._dismissTimeout) {
      clearTimeout(alertEl._dismissTimeout);
      alertEl._dismissTimeout = null;
    }

    // Wait for smooth transition before removing from DOM
    setTimeout(() => {
      const parent = alertEl.parentElement;
      alertEl.remove();
      if (parent && (parent.classList.contains('app-messages-wrapper') || parent.classList.contains('messages-container')) && parent.children.length === 0) {
        parent.style.transition = 'all 0.3s ease';
        parent.style.margin = '0';
        setTimeout(() => parent.remove(), 300);
      }
    }, 360);
  }
  window.dismissMessage = dismissMessage;

  function setupMessageAutoDismiss(el, defaultTimeout = 5000) {
    if (!el || el._dismissInitialized) return;
    el._dismissInitialized = true;

    // Check if auto-dismiss is disabled
    const attrVal = el.getAttribute('data-auto-dismiss');
    if (attrVal === 'false' || attrVal === '0' || attrVal === 'never') return;

    const timeoutMs = attrVal ? parseInt(attrVal, 10) : defaultTimeout;
    if (isNaN(timeoutMs) || timeoutMs <= 0) return;

    let remainingTime = timeoutMs;
    let startTime = Date.now();
    let timer = null;

    const startTimer = () => {
      startTime = Date.now();
      timer = setTimeout(() => {
        dismissMessage(el);
      }, remainingTime);
      el._dismissTimeout = timer;
    };

    const pauseTimer = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
        const elapsed = Date.now() - startTime;
        remainingTime = Math.max(remainingTime - elapsed, 600);
      }
    };

    el.addEventListener('mouseenter', pauseTimer);
    el.addEventListener('mouseleave', () => {
      if (!el.classList.contains('is-dismissing')) {
        startTimer();
      }
    });

    startTimer();
  }
  window.setupMessageAutoDismiss = setupMessageAutoDismiss;

  function initFlashMessages(root = document) {
    const alerts = root.querySelectorAll('.app-message-alert, .messages-container .alert, .platform-panel[data-auto-dismiss]');
    alerts.forEach(alert => {
      setupMessageAutoDismiss(alert);
    });
  }
  window.initFlashMessages = initFlashMessages;

  // Initialize on document load
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initFlashMessages());
  } else {
    initFlashMessages();
  }

  // Observe dynamically added messages
  if (typeof MutationObserver !== 'undefined') {
    const observer = new MutationObserver((mutations) => {
      mutations.forEach((mutation) => {
        mutation.addedNodes.forEach((node) => {
          if (node.nodeType === Node.ELEMENT_NODE) {
            if (node.matches && (node.matches('.app-message-alert') || node.matches('.alert'))) {
              setupMessageAutoDismiss(node);
            } else if (node.querySelectorAll) {
              initFlashMessages(node);
            }
          }
        });
      });
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }

  function showToast(message, isSuccess = true) {
    let container = document.getElementById('toastContainer');
    if (!container) {
      container = document.createElement('div');
      container.id = 'toastContainer';
      container.className = 'toast-container';
      container.style.cssText = 'position: fixed; top: 24px; right: 24px; z-index: 10000; display: flex; flex-direction: column; gap: 10px; max-width: 420px; width: calc(100% - 48px); pointer-events: none;';
      document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    const isError = isSuccess === false || isSuccess === 'error';
    const tag = isError ? 'error' : 'success';
    toast.className = `app-message-alert is-${tag} app-message-${tag}`;
    toast.setAttribute('role', 'alert');
    toast.setAttribute('data-auto-dismiss', '4500');
    toast.style.pointerEvents = 'auto';

    toast.innerHTML = `
      <div class="app-message-content">
        <div class="app-message-icon" aria-hidden="true">
          ${isError 
            ? '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>'
            : '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>'
          }
        </div>
        <div class="app-message-text">${escapeHtml(message)}</div>
      </div>
      <button type="button" class="app-message-close" onclick="dismissMessage(this)" aria-label="Dismiss notification" title="Dismiss">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <line x1="18" y1="6" x2="6" y2="18"></line>
          <line x1="6" y1="6" x2="18" y2="18"></line>
        </svg>
      </button>
      <div class="app-message-progress" style="animation-duration: 4.5s;" aria-hidden="true"></div>
    `;

    container.appendChild(toast);
    setupMessageAutoDismiss(toast, 4500);
  }
  window.showToast = showToast;



  // NOTIFICATION CENTER & PREFERENCES LOGIC
  // ==========================================
  let userNotificationPreferences = {};

  async function loadNotifications() {
    const listContainer = document.getElementById('notifListContainer');
    const badge = document.getElementById('notifUnreadBadge');
    const countTag = document.getElementById('notifCountTag');
    if (!listContainer) return;

    try {
      const response = await fetch('/api/invoices/notifications/');
      if (!response.ok) throw new Error('Failed to fetch notifications');
      const data = await response.json();
      const notifications = Array.isArray(data) ? data : (data.results || []);

      let unreadCount = 0;
      if (notifications.length === 0) {
        listContainer.innerHTML = '<div class="notif-empty">✨ You\'re all caught up! No notifications.</div>';
      } else {
        listContainer.innerHTML = '';
        notifications.forEach(notif => {
          if (!notif.read) unreadCount++;
          const item = document.createElement('div');
          item.className = 'notif-item' + (!notif.read ? ' unread' : '');
          item.id = `notifItem-${notif.id}`;

          const timeFormatted = formatPlatformDateTime(notif.created_at);

          item.innerHTML = `
            ${!notif.read ? '<span class="notif-dot"></span>' : '<span style="width:8px;"></span>'}
            <div class="notif-item-body" onclick="handleNotificationClick(${notif.id}, ${notif.invoice})">
              <div class="notif-item-title">
                <span>${escapeHtml(notif.title)}</span>
                <span class="notif-item-meta">${timeFormatted}</span>
              </div>
              <div class="notif-item-msg">${escapeHtml(notif.message)}</div>
              <div class="notif-item-meta" style="font-weight:600; color:var(--accent-primary);">Invoice #${escapeHtml(notif.invoice_number || notif.invoice)}</div>
            </div>
            ${!notif.read ? `<button type="button" class="btn-item-read" title="Mark as read" onclick="event.stopPropagation(); markNotificationAsRead(${notif.id}, null)">✓</button>` : ''}
          `;
          listContainer.appendChild(item);
        });
      }

      if (badge) {
        if (unreadCount > 0) {
          badge.textContent = unreadCount > 99 ? '99+' : unreadCount;
          badge.style.display = 'flex';
        } else {
          badge.style.display = 'none';
        }
      }
      if (countTag) {
        countTag.textContent = `${unreadCount} unread`;
      }
    } catch (err) {
      console.error('Error loading notifications:', err);
      if (listContainer) {
        listContainer.innerHTML = '<div class="notif-empty" style="color: #ef4444;">Failed to load notifications.</div>';
      }
    }
  }

  function toggleNotificationDropdown() {
    const menu = document.getElementById('notifDropdownMenu');
    if (!menu) return;
    const isVisible = menu.style.display === 'block';
    if (!isVisible) {
      menu.style.display = 'block';
      loadNotifications();
    } else {
      menu.style.display = 'none';
    }
  }

  function closeNotificationDropdown() {
    const menu = document.getElementById('notifDropdownMenu');
    if (menu) menu.style.display = 'none';
  }

  async function markNotificationAsRead(notifId, invoiceIdToNavigate) {
    try {
      const csrf = getCookie('csrftoken');
      await fetch(`/api/invoices/notifications/${notifId}/read/`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrf,
        },
      });
      loadNotifications();
      if (invoiceIdToNavigate) {
        window.location.href = `/invoices/${invoiceIdToNavigate}/`;
      }
    } catch (err) {
      console.error('Error marking notification as read:', err);
    }
  }

  function handleNotificationClick(notifId, invoiceId) {
    closeNotificationDropdown();
    markNotificationAsRead(notifId, invoiceId);
  }

  async function markAllNotificationsAsRead() {
    try {
      const csrf = getCookie('csrftoken');
      const response = await fetch('/api/invoices/notifications/read-all/', {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrf,
        },
      });
      if (response.ok) {
        showToast('All notifications marked as read', true);
        loadNotifications();
      }
    } catch (err) {
      console.error('Error marking all notifications as read:', err);
      showToast('Failed to mark all as read', false);
    }
  }

  // Close dropdown on outside click
  document.addEventListener('click', (e) => {
    const wrapper = document.getElementById('notifDropdownWrapper');
    if (wrapper && !wrapper.contains(e.target)) {
      closeNotificationDropdown();
    }
  });

  // Initialize notification badge on page load
  document.addEventListener('DOMContentLoaded', () => {
    loadNotifications();
  });

  // ==========================================
  // UNIVERSAL TABLE PAGINATION UTILITY
  // ==========================================
  function paginateTable(table, pageSize = 10) {
    if (!table) return;
    const tbody = table.querySelector('tbody');
    if (!tbody) return;

    // Don't duplicate if already paginated
    const container = table.closest('.table-responsive, .reports-table-container, .users-table-container, .pref-table-wrapper, .vendor-invoices-wrap, [style*="overflow-x: auto"]') || table;
    const existingFooter = container.nextElementSibling;
    if (existingFooter && existingFooter.classList.contains('universal-pagination-footer')) {
      existingFooter.remove();
    }

    // Get valid data rows
    const allRows = Array.from(tbody.querySelectorAll('tr')).filter(tr => {
      return !tr.id?.includes('empty') && !tr.id?.includes('noResults') && !tr.querySelector('td[colspan]');
    });

    if (allRows.length <= pageSize) {
      allRows.forEach(r => r.style.display = '');
      return;
    }

    let currentPage = 1;
    const totalPages = Math.ceil(allRows.length / pageSize);

    const footer = document.createElement('div');
    footer.className = 'pagination-footer universal-pagination-footer';
    footer.style.padding = '14px 18px';
    footer.style.display = 'flex';
    footer.style.justifyContent = 'space-between';
    footer.style.alignItems = 'center';

    const infoEl = document.createElement('div');
    infoEl.className = 'pagination-info';

    const controls = document.createElement('div');
    controls.className = 'pagination-controls';

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'btn-page-nav';
    prevBtn.innerHTML = '&larr; Previous';

    const pagesDiv = document.createElement('div');
    pagesDiv.className = 'pagination-pages';

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'btn-page-nav';
    nextBtn.innerHTML = 'Next &rarr;';

    controls.appendChild(prevBtn);
    controls.appendChild(pagesDiv);
    controls.appendChild(nextBtn);
    footer.appendChild(infoEl);
    footer.appendChild(controls);

    container.parentNode.insertBefore(footer, container.nextSibling);

    function renderPage(p) {
      currentPage = p;
      const start = (p - 1) * pageSize;
      const end = start + pageSize;

      allRows.forEach((row, idx) => {
        if (idx >= start && idx < end) {
          row.style.display = '';
        } else {
          row.style.display = 'none';
        }
      });

      infoEl.textContent = `Showing ${start + 1} to ${Math.min(end, allRows.length)} of ${allRows.length} entries`;
      prevBtn.disabled = currentPage <= 1;
      nextBtn.disabled = currentPage >= totalPages;

      pagesDiv.innerHTML = '';
      for (let i = 1; i <= totalPages; i++) {
        if (totalPages > 7 && Math.abs(i - currentPage) > 2 && i !== 1 && i !== totalPages) {
          if (i === 2 || i === totalPages - 1) {
            const dots = document.createElement('span');
            dots.textContent = '...';
            dots.style.padding = '0 4px';
            dots.style.color = 'var(--text-muted)';
            pagesDiv.appendChild(dots);
          }
          continue;
        }
        const pageBtn = document.createElement('button');
        pageBtn.type = 'button';
        pageBtn.className = `btn-page-number ${i === currentPage ? 'active' : ''}`;
        pageBtn.textContent = i;
        pageBtn.onclick = () => renderPage(i);
        pagesDiv.appendChild(pageBtn);
      }
    }

    prevBtn.onclick = () => { if (currentPage > 1) renderPage(currentPage - 1); };
    nextBtn.onclick = () => { if (currentPage < totalPages) renderPage(currentPage + 1); };

    renderPage(1);
  }

  // Auto-paginate tables tagged with data-paginate="true" or any table with > 10 rows that doesn't have custom pagination
  document.addEventListener('DOMContentLoaded', () => {
    setTimeout(() => {
      document.querySelectorAll('table[data-paginate="true"]').forEach(tbl => {
        paginateTable(tbl, 10);
      });
    }, 250);
  });

  // =========================================================================
  // UNIVERSAL DROPDOWN STACKING & ANCESTOR ELEVATION SYSTEM
  // Guarantees all custom selects, date pickers, range popups, and dropdowns
  // float ABOVE all sibling cards, tables, headers, and UI elements site-wide.
  // =========================================================================

  const DROPDOWN_ANCESTOR_SELECTOR = [
    '.platform-panel',
    '.platform-toolbar',
    '.platform-date-toolbar',
    '.platform-filter-group',
    '.content-card',
    '.dashboard-card',
    '.inv-basic-filter-card',
    '.inv-filter-panel',
    '.inv-basic-field',
    '.vendors-filter-bar',
    '.users-filter-bar',
    '.doc-filter-toolbar',
    '.reports-filter-bar',
    '.analytics-controls-group',
    '.doc-preview-header',
    '.doc-preview-controls',
    '.doc-selector-wrap',
    '.filter-container',
    '.filter-card',
    '.glass-card',
    '.data-card',
    '.table-responsive',
    '.platform-table-wrap',
    '.modal-body',
    '.modal-content',
    '[class*="panel"]',
    '[class*="card"]',
    '[class*="toolbar"]',
    '[class*="filter"]'
  ].join(', ');

  function elevateDropdownAncestors(startElement, isOpening) {
    if (!startElement) return;
    let curr = startElement.parentElement;
    while (curr && curr !== document.body && curr !== document.documentElement) {
      if (curr.matches && curr.matches(DROPDOWN_ANCESTOR_SELECTOR)) {
        if (isOpening) {
          curr.classList.add('has-elevated-dropdown');
          curr.style.zIndex = '12000';
        } else {
          const hasOtherOpen = curr.querySelector(
            '.custom-select-wrapper.open, .custom-date-picker-wrapper.open, .date-range-block.open'
          );
          if (!hasOtherOpen) {
            curr.classList.remove('has-elevated-dropdown');
            curr.style.zIndex = '';
          }
        }
      }
      curr = curr.parentElement;
    }
  }

  function cleanupAllElevatedAncestors() {
    document.querySelectorAll('.has-elevated-dropdown').forEach(el => {
      const hasOtherOpen = el.querySelector(
        '.custom-select-wrapper.open, .custom-date-picker-wrapper.open, .date-range-block.open'
      );
      if (!hasOtherOpen) {
        el.classList.remove('has-elevated-dropdown');
        el.style.zIndex = '';
      }
    });
  }

  // =========================================================================
  // MODERN CUSTOM SELECT DROPDOWN COMPONENT (WEBSITE DESIGN SYSTEM)
  // Replaces OS native dropdown popup with glassmorphic, animated UI dropdown.
  // Preserves native select value, form submissions, events, and validation.
  // =========================================================================

  function enhanceCustomSelect(selectEl) {
    if (!selectEl || selectEl.dataset.customSelectInit === 'true') return;
    if (selectEl.multiple || selectEl.size > 1) return;

    selectEl.dataset.customSelectInit = 'true';

    // 1. Create Wrapper
    const wrapper = document.createElement('div');
    wrapper.className = 'custom-select-wrapper';
    if (selectEl.id) {
      wrapper.id = 'customWrapper_' + selectEl.id;
    }

    // Auto-detect compact toolbars & filter dropdowns
    if (
      selectEl.classList.contains('platform-select') ||
      selectEl.classList.contains('vendors-select-filter') ||
      selectEl.classList.contains('users-select-filter') ||
      selectEl.classList.contains('doc-status-select') ||
      selectEl.classList.contains('doc-select-dropdown') ||
      selectEl.classList.contains('inv-select') ||
      selectEl.classList.contains('inv-basic-select') ||
      selectEl.closest('.platform-filter-group') ||
      selectEl.closest('.platform-toolbar') ||
      selectEl.closest('.filter-group') ||
      selectEl.closest('.vendors-filter-controls') ||
      selectEl.closest('.users-filter-controls') ||
      selectEl.closest('.doc-status-filter-wrapper') ||
      selectEl.closest('.doc-selector-wrap') ||
      selectEl.closest('.inv-basic-field') ||
      selectEl.closest('.inv-field-group') ||
      selectEl.closest('.inv-saved-filters-box') ||
      selectEl.dataset.compact === 'true'
    ) {
      wrapper.classList.add('compact');
    }

    // Insert wrapper before selectEl and move selectEl inside wrapper
    selectEl.parentNode.insertBefore(wrapper, selectEl);
    wrapper.appendChild(selectEl);
    selectEl.classList.add('custom-select-native');

    // 2. Build Trigger Button
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'custom-select-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');

    const valueSpan = document.createElement('span');
    valueSpan.className = 'custom-select-value';

    const selectedOpt = selectEl.options[selectEl.selectedIndex] || selectEl.options[0];
    valueSpan.textContent = selectedOpt ? selectedOpt.textContent : 'Select an option...';

    const arrowSpan = document.createElement('span');
    arrowSpan.className = 'custom-select-arrow';
    arrowSpan.innerHTML = `
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
        <polyline points="6 9 12 15 18 9"></polyline>
      </svg>
    `;

    trigger.appendChild(valueSpan);
    trigger.appendChild(arrowSpan);
    wrapper.appendChild(trigger);

    // Check if it's a date choosing dropdown
    const isDateDropdown = (
      (selectEl.id && selectEl.id.toLowerCase().includes('date')) ||
      (selectEl.name && selectEl.name.toLowerCase().includes('date')) ||
      selectEl.classList.contains('date-select') ||
      selectEl.dataset.dateSelect === 'true'
    );
    if (isDateDropdown) {
      wrapper.classList.add('date-dropdown');
      const dateIcon = document.createElement('span');
      dateIcon.className = 'custom-select-date-icon';
      dateIcon.innerHTML = `
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
          <line x1="16" y1="2" x2="16" y2="6"></line>
          <line x1="8" y1="2" x2="8" y2="6"></line>
          <line x1="3" y1="10" x2="21" y2="10"></line>
        </svg>
      `;
      trigger.insertBefore(dateIcon, valueSpan);
    }

    // 3. Build Menu List
    const menu = document.createElement('div');
    menu.className = 'custom-select-menu';
    menu.setAttribute('role', 'listbox');

    function renderOptions() {
      menu.innerHTML = '';
      Array.from(selectEl.options).forEach((opt, idx) => {
        const optDiv = document.createElement('div');
        optDiv.className = 'custom-select-option' + (opt.selected ? ' selected' : '');
        optDiv.setAttribute('role', 'option');
        optDiv.setAttribute('data-value', opt.value);
        optDiv.setAttribute('data-index', idx);
        optDiv.setAttribute('aria-selected', opt.selected ? 'true' : 'false');

        const textSpan = document.createElement('span');
        textSpan.className = 'custom-select-option-text';
        if (isDateDropdown) {
          let iconHtml = '';
          const lowerVal = String(opt.value).toLowerCase();
          const lowerText = String(opt.textContent).toLowerCase();
          if (lowerVal.includes('today') || lowerText.includes('today')) {
            iconHtml = `<span class="date-opt-icon">⚡</span>`;
          } else if (lowerVal.includes('week') || lowerText.includes('week')) {
            iconHtml = `<span class="date-opt-icon">🗓️</span>`;
          } else if (lowerVal.includes('month') || lowerText.includes('month')) {
            iconHtml = `<span class="date-opt-icon">📆</span>`;
          } else if (lowerVal.includes('year') || lowerText.includes('year')) {
            iconHtml = `<span class="date-opt-icon">📅</span>`;
          } else if (lowerVal === '' || lowerText.includes('all') || lowerText.includes('custom')) {
            iconHtml = `<span class="date-opt-icon">🗓️</span>`;
          }
          if (iconHtml) {
            textSpan.innerHTML = `${iconHtml}<span>${opt.textContent}</span>`;
          } else {
            textSpan.textContent = opt.textContent;
          }
        } else {
          textSpan.textContent = opt.textContent;
        }

        const checkSpan = document.createElement('span');
        checkSpan.className = 'custom-select-check';
        checkSpan.innerHTML = `
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"></polyline>
          </svg>
        `;

        optDiv.appendChild(textSpan);
        optDiv.appendChild(checkSpan);

        optDiv.addEventListener('click', (e) => {
          e.stopPropagation();
          selectOption(opt.value, opt.textContent);
        });

        menu.appendChild(optDiv);
      });
    }

    renderOptions();
    wrapper.appendChild(menu);

    function selectOption(val, text) {
      if (selectEl.value !== val) {
        selectEl.value = val;
        selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        selectEl.dispatchEvent(new Event('input', { bubbles: true }));
        if (typeof selectEl.onchange === 'function') {
          try { selectEl.onchange(); } catch (err) { console.debug(err); }
        }
      }
      updateSelectedState(val, text);
      closeMenu();
      trigger.focus();
    }

    function updateSelectedState(val, text) {
      valueSpan.textContent = text || (selectEl.options[selectEl.selectedIndex] ? selectEl.options[selectEl.selectedIndex].textContent : '');
      const options = menu.querySelectorAll('.custom-select-option');
      options.forEach(item => {
        if (item.getAttribute('data-value') === String(val)) {
          item.classList.add('selected');
          item.setAttribute('aria-selected', 'true');
        } else {
          item.classList.remove('selected');
          item.setAttribute('aria-selected', 'false');
        }
      });
    }

    // Position detection & floating viewport placement so modals/overflow containers never clip the menu
    function positionFloatingMenu() {
      const rect = trigger.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) {
        closeMenu();
        return;
      }
      const spaceBelow = window.innerHeight - rect.bottom;
      const spaceAbove = rect.top;
      const desiredHeight = Math.min(menu.scrollHeight || 260, 260);
      const openUpward = spaceBelow < desiredHeight + 14 && spaceAbove > spaceBelow;

      const widthVal = wrapper.closest('.doc-selector-wrap')
        ? Math.min(360, Math.max(rect.width, 220))
        : rect.width;
      const leftPos = Math.max(8, Math.min(rect.left, window.innerWidth - widthVal - 8));

      menu.style.position = 'fixed';
      menu.style.left = `${leftPos}px`;
      menu.style.right = 'auto';
      menu.style.width = `${widthVal}px`;
      menu.style.zIndex = '200000';

      if (openUpward) {
        wrapper.classList.add('open-upward');
        menu.classList.add('open-upward');
        menu.style.top = 'auto';
        menu.style.bottom = `${window.innerHeight - rect.top + 6}px`;
        menu.style.maxHeight = `${Math.min(260, Math.max(120, spaceAbove - 14))}px`;
      } else {
        wrapper.classList.remove('open-upward');
        menu.classList.remove('open-upward');
        menu.style.bottom = 'auto';
        menu.style.top = `${rect.bottom + 6}px`;
        menu.style.maxHeight = `${Math.min(260, Math.max(120, spaceBelow - 14))}px`;
      }
    }

    function handleFloatingReposition(e) {
      if (e && e.type === 'scroll' && e.target && (e.target === menu || menu.contains(e.target))) {
        return;
      }
      if (wrapper.classList.contains('open')) {
        positionFloatingMenu();
      }
    }

    function openMenu() {
      // Close other custom selects and date pickers first
      document.querySelectorAll('.custom-select-wrapper.open, .custom-date-picker-wrapper.open, .date-range-block.open').forEach(w => {
        if (w !== wrapper) {
          if (typeof w._closeMenu === 'function') {
            w._closeMenu();
          } else {
            w.classList.remove('open');
            w.classList.remove('active-focus');
            w.style.zIndex = '';
            const trig = w.querySelector('.custom-select-trigger');
            if (trig) trig.setAttribute('aria-expanded', 'false');
            elevateDropdownAncestors(w, false);
          }
        }
      });

      if (menu.parentElement !== document.body) {
        document.body.appendChild(menu);
      }
      positionFloatingMenu();
      wrapper.classList.add('open');
      menu.classList.add('open');
      wrapper.style.zIndex = '12500';
      trigger.setAttribute('aria-expanded', 'true');

      window.addEventListener('scroll', handleFloatingReposition, true);
      window.addEventListener('resize', handleFloatingReposition);

      elevateDropdownAncestors(wrapper, true);

      // Scroll selected option into view
      const activeOpt = menu.querySelector('.custom-select-option.selected');
      if (activeOpt) {
        activeOpt.scrollIntoView({ block: 'nearest' });
      }
    }

    function closeMenu() {
      wrapper.classList.remove('open', 'open-upward');
      menu.classList.remove('open', 'open-upward');
      wrapper.style.zIndex = '';
      menu.style.position = '';
      menu.style.top = '';
      menu.style.bottom = '';
      menu.style.left = '';
      menu.style.right = '';
      menu.style.width = '';
      menu.style.maxHeight = '';
      menu.style.zIndex = '';
      if (menu.parentElement !== wrapper) {
        wrapper.appendChild(menu);
      }
      window.removeEventListener('scroll', handleFloatingReposition, true);
      window.removeEventListener('resize', handleFloatingReposition);
      trigger.setAttribute('aria-expanded', 'false');
      elevateDropdownAncestors(wrapper, false);
    }

    wrapper._closeMenu = closeMenu;

    function toggleMenu() {
      if (wrapper.classList.contains('open')) {
        closeMenu();
      } else {
        openMenu();
      }
    }

    // Trigger click
    trigger.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      toggleMenu();
    });

    // Keyboard navigation on trigger
    trigger.addEventListener('keydown', (e) => {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
        e.preventDefault();
        if (!wrapper.classList.contains('open')) {
          openMenu();
        } else if (e.key === 'ArrowDown') {
          const next = menu.querySelector('.custom-select-option.highlighted')?.nextElementSibling || menu.firstElementChild;
          menu.querySelectorAll('.custom-select-option').forEach(o => o.classList.remove('highlighted'));
          if (next) { next.classList.add('highlighted'); next.scrollIntoView({ block: 'nearest' }); }
        } else if (e.key === 'ArrowUp') {
          const prev = menu.querySelector('.custom-select-option.highlighted')?.previousElementSibling || menu.lastElementChild;
          menu.querySelectorAll('.custom-select-option').forEach(o => o.classList.remove('highlighted'));
          if (prev) { prev.classList.add('highlighted'); prev.scrollIntoView({ block: 'nearest' }); }
        } else if (e.key === 'Enter' || e.key === ' ') {
          const highlighted = menu.querySelector('.custom-select-option.highlighted') || menu.querySelector('.custom-select-option.selected');
          if (highlighted) {
            selectOption(highlighted.getAttribute('data-value'), highlighted.querySelector('.custom-select-option-text').textContent);
          }
        }
      } else if (e.key === 'Escape') {
        closeMenu();
      }
    });

    // Sync if native select changes from outside (e.g. form reset or scripts)
    selectEl.addEventListener('change', () => {
      const curr = selectEl.options[selectEl.selectedIndex];
      if (curr) {
        updateSelectedState(curr.value, curr.textContent);
      }
    });

    // Intercept property setters so direct programmatic changes (e.g. selectEl.value = 'x') update UI
    try {
      const originalValueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
      if (originalValueDesc && originalValueDesc.set) {
        Object.defineProperty(selectEl, 'value', {
          get() {
            return originalValueDesc.get.call(this);
          },
          set(val) {
            originalValueDesc.set.call(this, val);
            const curr = selectEl.options[selectEl.selectedIndex];
            updateSelectedState(val, curr ? curr.textContent : '');
          },
          configurable: true
        });
      }

      const originalIndexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
      if (originalIndexDesc && originalIndexDesc.set) {
        Object.defineProperty(selectEl, 'selectedIndex', {
          get() {
            return originalIndexDesc.get.call(this);
          },
          set(idx) {
            originalIndexDesc.set.call(this, idx);
            const curr = selectEl.options[idx];
            if (curr) {
              updateSelectedState(curr.value, curr.textContent);
            }
          },
          configurable: true
        });
      }
    } catch (descErr) {
      console.debug('Custom select descriptor override skipped:', descErr);
    }

    // Observer to re-render options when option list is modified dynamically
    try {
      const optObserver = new MutationObserver(() => {
        renderOptions();
        const curr = selectEl.options[selectEl.selectedIndex];
        updateSelectedState(selectEl.value, curr ? curr.textContent : '');
      });
      optObserver.observe(selectEl, { childList: true, subtree: true });
    } catch (obsErr) {
      console.debug('Custom select observer skipped:', obsErr);
    }

    // Re-sync on form reset
    const form = selectEl.closest('form');
    if (form) {
      form.addEventListener('reset', () => {
        setTimeout(() => {
          const curr = selectEl.options[selectEl.selectedIndex];
          if (curr) updateSelectedState(curr.value, curr.textContent);
        }, 50);
      });
    }
  }

  // =========================================================================
  // UNIVERSAL CUSTOM DATEPICKER DROPDOWN COMPONENT (WEBSITE DESIGN SYSTEM)
  // Replaces OS native calendar dropdown with an interactive glassmorphic
  // calendar popup adhering to the project's purple/indigo aesthetic.
  // =========================================================================

  function enhanceCustomDatePicker(inputEl) {
    if (!inputEl || inputEl.dataset.customDatePickerInit === 'true') return;
    if (inputEl.type !== 'date') return;
    if (inputEl.closest('.date-range-block')) return;

    inputEl.dataset.customDatePickerInit = 'true';

    // 1. Wrap the date input
    const wrapper = document.createElement('div');
    wrapper.className = 'custom-date-picker-wrapper';
    if (
      inputEl.classList.contains('reports-date-input') ||
      inputEl.classList.contains('analytics-date-input') ||
      inputEl.classList.contains('inv-date-input') ||
      inputEl.closest('.inv-date-range-wrap') ||
      inputEl.closest('.reports-date-inputs') ||
      inputEl.closest('.custom-date-box') ||
      inputEl.closest('.date-range-block') ||
      inputEl.closest('.filter-custom-inputs')
    ) {
      wrapper.classList.add('compact');
    }

    inputEl.parentNode.insertBefore(wrapper, inputEl);
    wrapper.appendChild(inputEl);
    inputEl.classList.add('custom-date-native');

    // 2. Add Calendar Icon Button inside input wrapper
    const calBtn = document.createElement('button');
    calBtn.type = 'button';
    calBtn.className = 'custom-date-btn-trigger';
    calBtn.setAttribute('aria-label', 'Open calendar');
    calBtn.setAttribute('tabindex', '-1');
    calBtn.innerHTML = `
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
        <line x1="16" y1="2" x2="16" y2="6"></line>
        <line x1="8" y1="2" x2="8" y2="6"></line>
        <line x1="3" y1="10" x2="21" y2="10"></line>
      </svg>
    `;
    wrapper.appendChild(calBtn);

    // 3. Calendar Dropdown Menu Popup
    const popup = document.createElement('div');
    popup.className = 'custom-calendar-popup';
    popup.setAttribute('role', 'dialog');
    popup.setAttribute('aria-label', 'Calendar date picker');

    let currentYear, currentMonth;
    let calendarViewMode = 'days'; // 'days' | 'year' | 'month'

    function initCalendarDate() {
      calendarViewMode = 'days';
      if (inputEl.value) {
        const parts = inputEl.value.split('-').map(Number);
        if (parts.length === 3 && !isNaN(parts[0])) {
          currentYear = parts[0];
          currentMonth = parts[1] - 1;
          return;
        }
      }
      const today = new Date();
      currentYear = today.getFullYear();
      currentMonth = today.getMonth();
    }
    initCalendarDate();

    const monthNames = [
      'January', 'February', 'March', 'April', 'May', 'June',
      'July', 'August', 'September', 'October', 'November', 'December'
    ];

    function renderCalendar() {
      // 1. Year Selection Mode View
      if (calendarViewMode === 'year') {
        const startYear = 1970;
        const endYear = 2040;
        popup.innerHTML = `
          <div class="custom-cal-header">
            <button type="button" class="custom-cal-nav btn-cal-year-prev" title="Previous 12 Years">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
            </button>
            <div class="custom-cal-title">
              <span class="custom-cal-month" style="color: #6d28d9; cursor: pointer;" title="Back to Days">Select Year</span>
            </div>
            <button type="button" class="custom-cal-nav btn-cal-year-next" title="Next 12 Years">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
            </button>
          </div>
          <div class="custom-cal-years-container">
            <div class="custom-cal-years-grid"></div>
          </div>
          <div class="custom-cal-footer">
            <button type="button" class="custom-cal-quick-btn btn-back-days">← Back to Days</button>
            <button type="button" class="custom-cal-quick-btn btn-this-year" style="background: rgba(124, 58, 237, 0.1); color: #7c3aed;">Current Year</button>
          </div>
        `;

        const yearsGrid = popup.querySelector('.custom-cal-years-grid');
        for (let y = startYear; y <= endYear; y++) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'custom-cal-year-cell' + (y === currentYear ? ' is-selected' : '');
          btn.textContent = y;
          btn.dataset.year = y;
          btn.addEventListener('click', (e) => {
            e.preventDefault(); e.stopPropagation();
            currentYear = y;
            calendarViewMode = 'days';
            renderCalendar();
          });
          yearsGrid.appendChild(btn);
        }

        const selectedYearBtn = yearsGrid.querySelector('.is-selected');
        if (selectedYearBtn) {
          setTimeout(() => {
            selectedYearBtn.scrollIntoView({ block: 'center', behavior: 'auto' });
          }, 10);
        }

        popup.querySelector('.btn-cal-year-prev').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = Math.max(startYear, currentYear - 12);
          renderCalendar();
        });

        popup.querySelector('.btn-cal-year-next').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = Math.min(endYear, currentYear + 12);
          renderCalendar();
        });

        popup.querySelector('.btn-back-days').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderCalendar();
        });

        popup.querySelector('.custom-cal-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderCalendar();
        });

        popup.querySelector('.btn-this-year').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = new Date().getFullYear();
          calendarViewMode = 'days';
          renderCalendar();
        });
        return;
      }

      // 2. Month Selection Mode View
      if (calendarViewMode === 'month') {
        popup.innerHTML = `
          <div class="custom-cal-header">
            <button type="button" class="custom-cal-nav btn-cal-month-prev" title="Previous Year">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
            </button>
            <div class="custom-cal-title">
              <span class="custom-cal-month" style="color: #6d28d9; cursor: pointer;">Select Month (${currentYear})</span>
            </div>
            <button type="button" class="custom-cal-nav btn-cal-month-next" title="Next Year">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
            </button>
          </div>
          <div class="custom-cal-months-container">
            <div class="custom-cal-months-grid"></div>
          </div>
          <div class="custom-cal-footer">
            <button type="button" class="custom-cal-quick-btn btn-back-days">← Back to Days</button>
            <button type="button" class="custom-cal-quick-btn btn-pick-year-from-month" style="background: rgba(124, 58, 237, 0.1); color: #7c3aed;">Change Year (${currentYear})</button>
          </div>
        `;

        const monthsGrid = popup.querySelector('.custom-cal-months-grid');
        monthNames.forEach((mName, mIdx) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'custom-cal-month-cell' + (mIdx === currentMonth ? ' is-selected' : '');
          btn.textContent = mName.slice(0, 3);
          btn.title = mName;
          btn.addEventListener('click', (e) => {
            e.preventDefault(); e.stopPropagation();
            currentMonth = mIdx;
            calendarViewMode = 'days';
            renderCalendar();
          });
          monthsGrid.appendChild(btn);
        });

        popup.querySelector('.btn-cal-month-prev').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear--;
          renderCalendar();
        });

        popup.querySelector('.btn-cal-month-next').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear++;
          renderCalendar();
        });

        popup.querySelector('.btn-back-days').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderCalendar();
        });

        popup.querySelector('.custom-cal-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderCalendar();
        });

        popup.querySelector('.btn-pick-year-from-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'year';
          renderCalendar();
        });
        return;
      }

      // 3. Normal Days View (Preserves existing layout & aesthetic)
      popup.innerHTML = `
        <div class="custom-cal-header">
          <button type="button" class="custom-cal-nav btn-cal-prev" title="Previous Month (Shift+Click: Previous Year)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
          </button>
          <div class="custom-cal-title">
            <span class="custom-cal-month" title="Click to pick month">${monthNames[currentMonth]}</span>
            <span class="custom-cal-year" title="Click to pick year (or scroll wheel)">${currentYear}</span>
          </div>
          <button type="button" class="custom-cal-nav btn-cal-next" title="Next Month (Shift+Click: Next Year)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
          </button>
        </div>
        <div class="custom-cal-weekdays">
          <span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span>
        </div>
        <div class="custom-cal-days"></div>
        <div class="custom-cal-footer">
          <button type="button" class="custom-cal-quick-btn btn-today">Today</button>
          <button type="button" class="custom-cal-quick-btn btn-clear">Clear</button>
        </div>
      `;

      // Year click & mouse wheel
      const yearEl = popup.querySelector('.custom-cal-year');
      if (yearEl) {
        yearEl.addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'year';
          renderCalendar();
        });
        yearEl.addEventListener('wheel', (e) => {
          e.preventDefault(); e.stopPropagation();
          if (e.deltaY < 0) {
            currentYear++;
          } else {
            currentYear--;
          }
          renderCalendar();
        });
      }

      // Month click
      const monthEl = popup.querySelector('.custom-cal-month');
      if (monthEl) {
        monthEl.addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'month';
          renderCalendar();
        });
      }

      popup.querySelector('.btn-cal-prev').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        if (e.shiftKey) {
          currentYear--;
        } else {
          currentMonth--;
          if (currentMonth < 0) { currentMonth = 11; currentYear--; }
        }
        renderCalendar();
      });

      popup.querySelector('.btn-cal-next').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        if (e.shiftKey) {
          currentYear++;
        } else {
          currentMonth++;
          if (currentMonth > 11) { currentMonth = 0; currentYear++; }
        }
        renderCalendar();
      });

      popup.querySelector('.btn-today').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        const today = new Date();
        selectDate(today.getFullYear(), today.getMonth(), today.getDate());
      });

      popup.querySelector('.btn-clear').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        inputEl.value = '';
        inputEl.dispatchEvent(new Event('change', { bubbles: true }));
        inputEl.dispatchEvent(new Event('input', { bubbles: true }));
        if (typeof inputEl.onchange === 'function') {
          try { inputEl.onchange(); } catch(err) { console.debug(err); }
        }
        closeCalendar();
      });

      const daysContainer = popup.querySelector('.custom-cal-days');
      const firstDayIndex = new Date(currentYear, currentMonth, 1).getDay();
      const daysInCurrentMonth = new Date(currentYear, currentMonth + 1, 0).getDate();
      const daysInPrevMonth = new Date(currentYear, currentMonth, 0).getDate();

      const today = new Date();
      const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
      const selectedVal = inputEl.value;

      // Previous month filler days
      for (let i = firstDayIndex - 1; i >= 0; i--) {
        const dayNum = daysInPrevMonth - i;
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell other-month';
        cell.textContent = dayNum;
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          let prevM = currentMonth - 1, prevY = currentYear;
          if (prevM < 0) { prevM = 11; prevY--; }
          selectDate(prevY, prevM, dayNum);
        });
        daysContainer.appendChild(cell);
      }

      // Current month days
      for (let d = 1; d <= daysInCurrentMonth; d++) {
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell';
        cell.textContent = d;

        const dateStr = `${currentYear}-${String(currentMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        if (dateStr === todayStr) {
          cell.classList.add('is-today');
        }
        if (dateStr === selectedVal) {
          cell.classList.add('is-selected');
        }

        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          selectDate(currentYear, currentMonth, d);
        });
        daysContainer.appendChild(cell);
      }

      // Next month filler days (fill up to full 7-day row)
      const totalRendered = firstDayIndex + daysInCurrentMonth;
      const remaining = (totalRendered % 7 === 0) ? 0 : (7 - (totalRendered % 7));
      for (let n = 1; n <= remaining; n++) {
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell other-month';
        cell.textContent = n;
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          let nextM = currentMonth + 1, nextY = currentYear;
          if (nextM > 11) { nextM = 0; nextY++; }
          selectDate(nextY, nextM, n);
        });
        daysContainer.appendChild(cell);
      }
    }

    function selectDate(y, m, d) {
      const formatted = `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      inputEl.value = formatted;
      inputEl.dispatchEvent(new Event('change', { bubbles: true }));
      inputEl.dispatchEvent(new Event('input', { bubbles: true }));
      if (typeof inputEl.onchange === 'function') {
        try { inputEl.onchange(); } catch (err) { console.debug(err); }
      }
      closeCalendar();
    }

    wrapper.appendChild(popup);

    function adjustPosition() {
      const rect = inputEl.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      if (spaceBelow < 320 && rect.top > 320) {
        wrapper.classList.add('open-upward');
      } else {
        wrapper.classList.remove('open-upward');
      }

      const spaceRight = window.innerWidth - rect.left;
      if (spaceRight < 300) {
        wrapper.classList.add('open-leftward');
      } else {
        wrapper.classList.remove('open-leftward');
      }
    }

    function openCalendar() {
      document.querySelectorAll('.custom-date-picker-wrapper.open, .custom-select-wrapper.open, .date-range-block.open').forEach(w => {
        if (w !== wrapper) {
          if (typeof w._closeMenu === 'function') {
            w._closeMenu();
          } else {
            w.classList.remove('open');
            w.classList.remove('active-focus');
            w.style.zIndex = '';
            elevateDropdownAncestors(w, false);
          }
        }
      });

      initCalendarDate();
      renderCalendar();
      adjustPosition();
      wrapper.classList.add('open');
      wrapper.style.zIndex = '12500';

      const parentRangeBlock = wrapper.closest('.date-range-block');
      if (parentRangeBlock) {
        parentRangeBlock.classList.add('active-focus');
      }

      elevateDropdownAncestors(wrapper, true);
    }

    function closeCalendar() {
      wrapper.classList.remove('open');
      wrapper.style.zIndex = '';

      const parentRangeBlock = wrapper.closest('.date-range-block');
      if (parentRangeBlock && !parentRangeBlock.querySelector('.custom-date-picker-wrapper.open')) {
        parentRangeBlock.classList.remove('active-focus');
      }

      elevateDropdownAncestors(wrapper, false);
    }

    calBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (wrapper.classList.contains('open')) {
        closeCalendar();
      } else {
        openCalendar();
      }
    });

    inputEl.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!wrapper.classList.contains('open')) {
        openCalendar();
      }
    });

    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeCalendar();
    });
  }

  // =========================================================================
  // UNIVERSAL CONNECTED DATE RANGE PICKER (ONE UNIFIED CALENDAR PICKER)
  // Connects From and To date inputs so users can pick both dates from one picker!
  // =========================================================================

  function enhanceCustomDateRangePicker(block) {
    if (!block || block.dataset.customRangePickerInit === 'true') return;
    const inputs = block.querySelectorAll('input[type="date"]');
    if (inputs.length < 2) return;

    block.dataset.customRangePickerInit = 'true';
    const fromInput = inputs[0];
    const toInput = inputs[1];

    fromInput.dataset.customDatePickerInit = 'true';
    toInput.dataset.customDatePickerInit = 'true';
    fromInput.classList.add('custom-date-native');
    toInput.classList.add('custom-date-native');

    // Add unified calendar trigger button at the end of block if not present
    let calBtn = block.querySelector('.date-range-cal-btn');
    if (!calBtn) {
      calBtn = document.createElement('button');
      calBtn.type = 'button';
      calBtn.className = 'date-range-cal-btn';
      calBtn.setAttribute('aria-label', 'Open date range calendar');
      calBtn.setAttribute('tabindex', '-1');
      calBtn.innerHTML = `
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
          <line x1="16" y1="2" x2="16" y2="6"></line>
          <line x1="8" y1="2" x2="8" y2="6"></line>
          <line x1="3" y1="10" x2="21" y2="10"></line>
        </svg>
      `;
      block.appendChild(calBtn);
    }

    // Single unified calendar popup for the entire date range block
    const popup = document.createElement('div');
    popup.className = 'custom-range-calendar-popup';
    popup.setAttribute('role', 'dialog');
    popup.setAttribute('aria-label', 'Date range picker');
    block.appendChild(popup);

    let currentYear, currentMonth;
    let calendarViewMode = 'days'; // 'days' | 'year' | 'month'
    let tempFrom = null, tempTo = null, hoverDate = null;
    let selectingPhase = 0; // 0: pick start, 1: pick end

    function initCalendarState() {
      calendarViewMode = 'days';
      tempFrom = fromInput.value || null;
      tempTo = toInput.value || null;
      hoverDate = null;
      selectingPhase = 0;

      if (tempFrom) {
        const parts = tempFrom.split('-').map(Number);
        if (parts.length === 3 && !isNaN(parts[0])) {
          currentYear = parts[0];
          currentMonth = parts[1] - 1;
          return;
        }
      }
      const today = new Date();
      currentYear = today.getFullYear();
      currentMonth = today.getMonth();
    }
    initCalendarState();

    const monthNames = [
      'January', 'February', 'March', 'April', 'May', 'June',
      'July', 'August', 'September', 'October', 'November', 'December'
    ];

    function formatShortDate(dStr) {
      if (!dStr) return '';
      const p = dStr.split('-');
      if (p.length !== 3) return dStr;
      const mShort = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][Number(p[1]) - 1] || p[1];
      return `${mShort} ${Number(p[2])}`;
    }

    function renderRangeCalendar() {
      // 1. Year Selection Mode View (Quick Pick Any Year without Repeated Taps)
      if (calendarViewMode === 'year') {
        const startYear = 1970;
        const endYear = 2040;
        popup.innerHTML = `
          <div class="custom-cal-header">
            <button type="button" class="custom-cal-nav btn-range-year-prev" title="Previous 12 Years">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
            </button>
            <div class="custom-cal-title">
              <span class="custom-cal-month" style="color: #6d28d9; cursor: pointer;" title="Back to Days">Select Year</span>
            </div>
            <button type="button" class="custom-cal-nav btn-range-year-next" title="Next 12 Years">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
            </button>
          </div>

          <div class="custom-range-status-bar">
            <span class="range-step-badge">Year</span> Click a year to jump &bull; Scroll for more
          </div>

          <div class="custom-cal-years-container">
            <div class="custom-cal-years-grid"></div>
          </div>

          <div class="custom-cal-footer">
            <button type="button" class="custom-cal-quick-btn btn-back-days">← Back to Days</button>
            <button type="button" class="custom-cal-quick-btn btn-this-year" style="background: rgba(124, 58, 237, 0.1); color: #7c3aed;">Current Year</button>
          </div>
        `;

        const yearsGrid = popup.querySelector('.custom-cal-years-grid');
        for (let y = startYear; y <= endYear; y++) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'custom-cal-year-cell' + (y === currentYear ? ' is-selected' : '');
          btn.textContent = y;
          btn.dataset.year = y;
          btn.addEventListener('click', (e) => {
            e.preventDefault(); e.stopPropagation();
            currentYear = y;
            calendarViewMode = 'days';
            renderRangeCalendar();
          });
          yearsGrid.appendChild(btn);
        }

        const selectedYearBtn = yearsGrid.querySelector('.is-selected');
        if (selectedYearBtn) {
          setTimeout(() => {
            selectedYearBtn.scrollIntoView({ block: 'center', behavior: 'auto' });
          }, 10);
        }

        popup.querySelector('.btn-range-year-prev').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = Math.max(startYear, currentYear - 12);
          renderRangeCalendar();
        });

        popup.querySelector('.btn-range-year-next').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = Math.min(endYear, currentYear + 12);
          renderRangeCalendar();
        });

        popup.querySelector('.btn-back-days').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderRangeCalendar();
        });

        popup.querySelector('.custom-cal-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderRangeCalendar();
        });

        popup.querySelector('.btn-this-year').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear = new Date().getFullYear();
          calendarViewMode = 'days';
          renderRangeCalendar();
        });
        return;
      }

      // 2. Month Selection Mode View
      if (calendarViewMode === 'month') {
        popup.innerHTML = `
          <div class="custom-cal-header">
            <button type="button" class="custom-cal-nav btn-range-month-prev" title="Previous Year">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
            </button>
            <div class="custom-cal-title">
              <span class="custom-cal-month" style="color: #6d28d9; cursor: pointer;">Select Month (${currentYear})</span>
            </div>
            <button type="button" class="custom-cal-nav btn-range-month-next" title="Next Year">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
            </button>
          </div>

          <div class="custom-range-status-bar">
            <span class="range-step-badge">Month</span> Click any month in ${currentYear}
          </div>

          <div class="custom-cal-months-container">
            <div class="custom-cal-months-grid"></div>
          </div>

          <div class="custom-cal-footer">
            <button type="button" class="custom-cal-quick-btn btn-back-days">← Back to Days</button>
            <button type="button" class="custom-cal-quick-btn btn-pick-year-from-month" style="background: rgba(124, 58, 237, 0.1); color: #7c3aed;">Change Year (${currentYear})</button>
          </div>
        `;

        const monthsGrid = popup.querySelector('.custom-cal-months-grid');
        monthNames.forEach((mName, mIdx) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'custom-cal-month-cell' + (mIdx === currentMonth ? ' is-selected' : '');
          btn.textContent = mName.slice(0, 3);
          btn.title = mName;
          btn.addEventListener('click', (e) => {
            e.preventDefault(); e.stopPropagation();
            currentMonth = mIdx;
            calendarViewMode = 'days';
            renderRangeCalendar();
          });
          monthsGrid.appendChild(btn);
        });

        popup.querySelector('.btn-range-month-prev').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear--;
          renderRangeCalendar();
        });

        popup.querySelector('.btn-range-month-next').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          currentYear++;
          renderRangeCalendar();
        });

        popup.querySelector('.btn-back-days').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderRangeCalendar();
        });

        popup.querySelector('.custom-cal-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'days';
          renderRangeCalendar();
        });

        popup.querySelector('.btn-pick-year-from-month').addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'year';
          renderRangeCalendar();
        });
        return;
      }

      // 3. Normal Days View (Preserves existing layout & aesthetic)
      let statusHint = '';
      if (selectingPhase === 0) {
        if (tempFrom && tempTo) {
          statusHint = `<span class="range-step-badge done">&#10003; Range:</span> <strong>${formatShortDate(tempFrom)} &rarr; ${formatShortDate(tempTo)}</strong>`;
        } else {
          statusHint = `<span class="range-step-badge">Step 1</span> Select start date`;
        }
      } else {
        statusHint = `<span class="range-step-badge">Step 2</span> Select end date (From: <strong>${formatShortDate(tempFrom)}</strong>)`;
      }

      popup.innerHTML = `
        <div class="custom-cal-header">
          <button type="button" class="custom-cal-nav btn-range-prev" title="Previous Month (Shift+Click: Previous Year)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="15 18 9 12 15 6"></polyline></svg>
          </button>
          <div class="custom-cal-title">
            <span class="custom-cal-month" title="Click to pick month">${monthNames[currentMonth]}</span>
            <span class="custom-cal-year" title="Click to pick year (or scroll wheel)">${currentYear}</span>
          </div>
          <button type="button" class="custom-cal-nav btn-range-next" title="Next Month (Shift+Click: Next Year)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 18 15 12 9 6"></polyline></svg>
          </button>
        </div>

        <div class="custom-range-status-bar">
          ${statusHint}
        </div>

        <div class="custom-cal-weekdays">
          <span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span>
        </div>

        <div class="custom-cal-days"></div>

        <div class="custom-range-presets-row">
          <button type="button" class="range-preset-chip" data-preset="today">Today</button>
          <button type="button" class="range-preset-chip" data-preset="7d">Last 7D</button>
          <button type="button" class="range-preset-chip" data-preset="month">This Month</button>
          <button type="button" class="range-preset-chip" data-preset="30d">Last 30D</button>
        </div>

        <div class="custom-cal-footer">
          <button type="button" class="custom-cal-quick-btn btn-clear-range">Clear</button>
          <button type="button" class="custom-cal-quick-btn btn-apply-range" style="background: #7c3aed; color: #ffffff; border-color: #7c3aed;">Apply</button>
        </div>
      `;

      // Year click & mouse wheel on year
      const yearEl = popup.querySelector('.custom-cal-year');
      if (yearEl) {
        yearEl.addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'year';
          renderRangeCalendar();
        });
        yearEl.addEventListener('wheel', (e) => {
          e.preventDefault(); e.stopPropagation();
          if (e.deltaY < 0) {
            currentYear++;
          } else {
            currentYear--;
          }
          renderRangeCalendar();
        });
      }

      // Month click
      const monthEl = popup.querySelector('.custom-cal-month');
      if (monthEl) {
        monthEl.addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          calendarViewMode = 'month';
          renderRangeCalendar();
        });
      }

      popup.querySelector('.btn-range-prev').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        if (e.shiftKey) {
          currentYear--;
        } else {
          currentMonth--;
          if (currentMonth < 0) { currentMonth = 11; currentYear--; }
        }
        renderRangeCalendar();
      });

      popup.querySelector('.btn-range-next').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        if (e.shiftKey) {
          currentYear++;
        } else {
          currentMonth++;
          if (currentMonth > 11) { currentMonth = 0; currentYear++; }
        }
        renderRangeCalendar();
      });

      // Quick preset handlers
      popup.querySelectorAll('.range-preset-chip').forEach(btn => {
        btn.addEventListener('click', (e) => {
          e.preventDefault(); e.stopPropagation();
          applyPresetRange(btn.dataset.preset);
        });
      });

      popup.querySelector('.btn-clear-range').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        tempFrom = null;
        tempTo = null;
        selectingPhase = 0;
        fromInput.value = '';
        toInput.value = '';
        dispatchEvents();
        closeRangeCalendar();
      });

      popup.querySelector('.btn-apply-range').addEventListener('click', (e) => {
        e.preventDefault(); e.stopPropagation();
        if (tempFrom && !tempTo) tempTo = tempFrom;
        if (tempFrom && tempTo) {
          fromInput.value = tempFrom;
          toInput.value = tempTo;
          dispatchEvents();
        }
        closeRangeCalendar();
      });

      // Build day cells
      const daysContainer = popup.querySelector('.custom-cal-days');
      const firstDayIndex = new Date(currentYear, currentMonth, 1).getDay();
      const daysInCurrentMonth = new Date(currentYear, currentMonth + 1, 0).getDate();
      const daysInPrevMonth = new Date(currentYear, currentMonth, 0).getDate();

      const today = new Date();
      const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

      // Previous month trailing cells
      for (let i = firstDayIndex - 1; i >= 0; i--) {
        const dayNum = daysInPrevMonth - i;
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell other-month';
        cell.textContent = dayNum;
        let prevM = currentMonth - 1, prevY = currentYear;
        if (prevM < 0) { prevM = 11; prevY--; }
        const dStr = `${prevY}-${String(prevM + 1).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`;
        decorateRangeCell(cell, dStr, todayStr);
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          onDateCellClicked(dStr);
        });
        daysContainer.appendChild(cell);
      }

      // Current month cells
      for (let d = 1; d <= daysInCurrentMonth; d++) {
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell';
        cell.textContent = d;
        const dStr = `${currentYear}-${String(currentMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        decorateRangeCell(cell, dStr, todayStr);

        cell.addEventListener('mouseenter', () => {
          if (selectingPhase === 1 && tempFrom) {
            hoverDate = dStr;
            updateHoverHighlight(daysContainer);
          }
        });

        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          onDateCellClicked(dStr);
        });
        daysContainer.appendChild(cell);
      }

      // Next month filler cells
      const totalRendered = firstDayIndex + daysInCurrentMonth;
      const remaining = (totalRendered % 7 === 0) ? 0 : (7 - (totalRendered % 7));
      for (let n = 1; n <= remaining; n++) {
        const cell = document.createElement('div');
        cell.className = 'custom-cal-cell other-month';
        cell.textContent = n;
        let nextM = currentMonth + 1, nextY = currentYear;
        if (nextM > 11) { nextM = 0; nextY++; }
        const dStr = `${nextY}-${String(nextM + 1).padStart(2, '0')}-${String(n).padStart(2, '0')}`;
        decorateRangeCell(cell, dStr, todayStr);
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          onDateCellClicked(dStr);
        });
        daysContainer.appendChild(cell);
      }
    }

    function decorateRangeCell(cell, dStr, todayStr) {
      cell.dataset.date = dStr;
      if (dStr === todayStr) cell.classList.add('is-today');

      if (tempFrom && dStr === tempFrom) {
        cell.classList.add('range-start');
      }
      if (tempTo && dStr === tempTo) {
        cell.classList.add('range-end');
      }
      if (tempFrom && tempTo && dStr > tempFrom && dStr < tempTo) {
        cell.classList.add('in-range');
      }
    }

    function updateHoverHighlight(container) {
      if (!tempFrom || !hoverDate) return;
      const cells = container.querySelectorAll('.custom-cal-cell');
      cells.forEach(c => {
        const cd = c.dataset.date;
        if (!cd) return;
        if (cd > tempFrom && cd <= hoverDate) {
          c.classList.add('range-hover');
        } else {
          c.classList.remove('range-hover');
        }
      });
    }

    function onDateCellClicked(dateStr) {
      if (selectingPhase === 0) {
        tempFrom = dateStr;
        tempTo = null;
        selectingPhase = 1;
        fromInput.value = tempFrom;
        toInput.value = '';
        renderRangeCalendar();
      } else {
        if (dateStr < tempFrom) {
          // Reset start date if an earlier date was clicked
          tempFrom = dateStr;
          tempTo = null;
          selectingPhase = 1;
          fromInput.value = tempFrom;
          toInput.value = '';
          renderRangeCalendar();
        } else {
          tempTo = dateStr;
          selectingPhase = 0;
          fromInput.value = tempFrom;
          toInput.value = tempTo;
          renderRangeCalendar();
          dispatchEvents();
          // Auto close after brief smooth feedback
          setTimeout(() => {
            closeRangeCalendar();
          }, 240);
        }
      }
    }

    function applyPresetRange(preset) {
      const now = new Date();
      const pad = n => String(n).padStart(2, '0');
      const fmt = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

      let startD, endD = new Date();
      if (preset === 'today') {
        startD = new Date();
      } else if (preset === '7d') {
        startD = new Date(now.getTime() - 6 * 24 * 60 * 60 * 1000);
      } else if (preset === 'month') {
        startD = new Date(now.getFullYear(), now.getMonth(), 1);
      } else if (preset === '30d') {
        startD = new Date(now.getTime() - 29 * 24 * 60 * 60 * 1000);
      }

      tempFrom = fmt(startD);
      tempTo = fmt(endD);
      selectingPhase = 0;
      fromInput.value = tempFrom;
      toInput.value = tempTo;
      dispatchEvents();
      closeRangeCalendar();
    }

    function dispatchEvents() {
      fromInput.dispatchEvent(new Event('change', { bubbles: true }));
      fromInput.dispatchEvent(new Event('input', { bubbles: true }));
      toInput.dispatchEvent(new Event('change', { bubbles: true }));
      toInput.dispatchEvent(new Event('input', { bubbles: true }));
      if (typeof fromInput.onchange === 'function') {
        try { fromInput.onchange(); } catch(err) { console.debug(err); }
      }
      if (typeof toInput.onchange === 'function') {
        try { toInput.onchange(); } catch(err) { console.debug(err); }
      }
    }

    function adjustPosition() {
      const rect = block.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      if (spaceBelow < 340 && rect.top > 340) {
        block.classList.add('open-upward');
      } else {
        block.classList.remove('open-upward');
      }

      const spaceRight = window.innerWidth - rect.left;
      if (spaceRight < 310) {
        block.classList.add('open-leftward');
      } else {
        block.classList.remove('open-leftward');
      }
    }

    function openRangeCalendar() {
      document.querySelectorAll('.custom-date-picker-wrapper.open, .custom-select-wrapper.open, .date-range-block.open').forEach(w => {
        if (w !== block) {
          if (typeof w._closeMenu === 'function') {
            w._closeMenu();
          } else {
            w.classList.remove('open');
            w.classList.remove('active-focus');
            w.style.zIndex = '';
            elevateDropdownAncestors(w, false);
          }
        }
      });

      initCalendarState();
      renderRangeCalendar();
      adjustPosition();
      block.classList.add('open');
      block.classList.add('active-focus');
      block.style.zIndex = '12500';

      elevateDropdownAncestors(block, true);
    }

    function closeRangeCalendar() {
      block.classList.remove('open');
      block.classList.remove('active-focus');
      block.style.zIndex = '';

      elevateDropdownAncestors(block, false);
    }

    // Trigger listeners
    calBtn.addEventListener('click', (e) => {
      e.preventDefault(); e.stopPropagation();
      if (block.classList.contains('open')) {
        closeRangeCalendar();
      } else {
        openRangeCalendar();
      }
    });

    fromInput.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!block.classList.contains('open')) openRangeCalendar();
    });

    toInput.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!block.classList.contains('open')) openRangeCalendar();
    });

    block.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeRangeCalendar();
    });
  }

  // Global outside-click listener
  document.addEventListener('click', (e) => {
    let closedAny = false;
    if (!e.target.closest('.custom-select-wrapper') && !e.target.closest('.custom-select-menu')) {
      document.querySelectorAll('.custom-select-wrapper.open').forEach(w => {
        if (typeof w._closeMenu === 'function') {
          w._closeMenu();
        } else {
          w.classList.remove('open');
          w.style.zIndex = '';
          const trig = w.querySelector('.custom-select-trigger');
          if (trig) trig.setAttribute('aria-expanded', 'false');
        }
        closedAny = true;
      });
    }
    if (!e.target.closest('.custom-date-picker-wrapper') && !e.target.closest('.date-range-block')) {
      document.querySelectorAll('.custom-date-picker-wrapper.open, .date-range-block.open').forEach(w => {
        w.classList.remove('open');
        w.classList.remove('active-focus');
        w.style.zIndex = '';
        closedAny = true;
      });
    }
    if (closedAny) {
      cleanupAllElevatedAncestors();
    }
  });

  function initAllCustomSelects(root = document) {
    const selects = root.querySelectorAll(
      'select:not([multiple]):not([data-native-select])'
    );
    selects.forEach(sel => {
      if (sel.size <= 1) {
        enhanceCustomSelect(sel);
      }
    });

    // 1. Initialize connected Date Range blocks first (single calendar for both dates)
    const rangeBlocks = root.querySelectorAll('.date-range-block');
    rangeBlocks.forEach(block => enhanceCustomDateRangePicker(block));

    // 2. Initialize remaining standalone date pickers
    const dateInputs = root.querySelectorAll('input[type="date"]:not([data-native-date])');
    dateInputs.forEach(inp => enhanceCustomDatePicker(inp));
  }

  // Expose to window for dynamic use
  window.enhanceCustomSelect = enhanceCustomSelect;
  window.enhanceCustomDatePicker = enhanceCustomDatePicker;
  window.enhanceCustomDateRangePicker = enhanceCustomDateRangePicker;
  window.initAllCustomSelects = initAllCustomSelects;

  // Auto-initialize custom selects and date pickers when DOM is ready
  document.addEventListener('DOMContentLoaded', () => {
    initAllCustomSelects();

    // Observe dynamically inserted select and date elements
    try {
      const docObserver = new MutationObserver((mutations) => {
        for (const m of mutations) {
          for (const node of m.addedNodes) {
            if (node.nodeType === 1) {
              if (node.tagName === 'SELECT' && !node.multiple && node.dataset.nativeSelect !== 'true') {
                enhanceCustomSelect(node);
              } else if (node.classList && node.classList.contains('date-range-block')) {
                enhanceCustomDateRangePicker(node);
              } else if (node.tagName === 'INPUT' && node.type === 'date' && node.dataset.nativeDate !== 'true') {
                enhanceCustomDatePicker(node);
              } else if (node.querySelectorAll) {
                node.querySelectorAll('select:not([multiple]):not([data-native-select])').forEach(sel => {
                  if (sel.size <= 1) enhanceCustomSelect(sel);
                });
                node.querySelectorAll('.date-range-block').forEach(blk => {
                  enhanceCustomDateRangePicker(blk);
                });
                node.querySelectorAll('input[type="date"]:not([data-native-date])').forEach(inp => {
                  enhanceCustomDatePicker(inp);
                });
              }
            }
          }
        }
      });
      docObserver.observe(document.body || document.documentElement, { childList: true, subtree: true });
    } catch (e) {
      console.debug('Document observer error:', e);
    }
  });

  // =========================================================================
  // GLOBAL PLATFORM FORMATTING UTILITIES (CURRENCY & TIMEZONE DATES)
  // =========================================================================

  function getPlatformCurrency() {
    return (window.PLATFORM_SETTINGS && window.PLATFORM_SETTINGS.defaultCurrency) || 'USD';
  }

  function getPlatformTimezone() {
    return (window.PLATFORM_SETTINGS && window.PLATFORM_SETTINGS.defaultTimezone) || undefined;
  }

  function formatCurrency(val, currency) {
    if (val === null || val === undefined || isNaN(val)) val = 0;
    const num = Number(val);
    const curr = currency || getPlatformCurrency();
    const symbolMap = {
      'USD': '$',
      'EUR': '€',
      'GBP': '£',
      'INR': '₹',
      'CAD': 'CA$',
      'AUD': 'A$'
    };
    const sym = symbolMap[String(curr).toUpperCase()] || (curr ? (curr + ' ') : '$');
    return `${sym}${num.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  window.formatCurrency = formatCurrency;

  function formatPlatformDate(dateVal) {
    if (!dateVal) return '—';
    const d = new Date(dateVal);
    if (isNaN(d.getTime())) return String(dateVal);
    const tz = getPlatformTimezone();
    try {
      return d.toLocaleDateString(undefined, {
        timeZone: tz,
        year: 'numeric',
        month: 'short',
        day: 'numeric'
      });
    } catch (e) {
      return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    }
  }
  window.formatPlatformDate = formatPlatformDate;

  function formatPlatformDateTime(dateVal) {
    if (!dateVal) return '—';
    const d = new Date(dateVal);
    if (isNaN(d.getTime())) return String(dateVal);
    const tz = getPlatformTimezone();
    try {
      return d.toLocaleString(undefined, {
        timeZone: tz,
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch (e) {
      return d.toLocaleString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    }
  }
  window.formatPlatformDateTime = formatPlatformDateTime;


