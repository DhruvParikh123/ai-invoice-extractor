/**
 * AI INVOICE ASSISTANT - SIDEBAR & SHELL NAVIGATION CONTROLLER
 */

(function () {
  'use strict';

  // Apply persisted collapse state on desktop before full render to prevent flicker
  function initSidebarState() {
    const isDesktop = window.innerWidth > 1024;
    const isCollapsed = localStorage.getItem('aia_sidebar_collapsed') === 'true';
    const sidebar = document.getElementById('appSidebar');

    if (sidebar && isDesktop && isCollapsed) {
      sidebar.classList.add('sidebar-collapsed');
    }
  }

  // Toggle collapse state on desktop
  window.toggleSidebarCollapse = function () {
    const sidebar = document.getElementById('appSidebar');
    if (!sidebar) return;

    const willCollapse = !sidebar.classList.contains('sidebar-collapsed');
    sidebar.classList.toggle('sidebar-collapsed', willCollapse);
    localStorage.setItem('aia_sidebar_collapsed', willCollapse ? 'true' : 'false');
  };

  // Toggle mobile drawer
  window.toggleMobileSidebar = function () {
    const sidebar = document.getElementById('appSidebar');
    const backdrop = document.getElementById('sidebarBackdrop');
    if (!sidebar) return;

    const isOpen = sidebar.classList.contains('mobile-open');
    if (isOpen) {
      window.closeMobileSidebar();
    } else {
      sidebar.classList.add('mobile-open');
      if (backdrop) backdrop.classList.add('active');
      document.body.style.overflow = 'hidden';
    }
  };

  // Close mobile drawer
  window.closeMobileSidebar = function () {
    const sidebar = document.getElementById('appSidebar');
    const backdrop = document.getElementById('sidebarBackdrop');

    if (sidebar) sidebar.classList.remove('mobile-open');
    if (backdrop) backdrop.classList.remove('active');
    document.body.style.overflow = '';
  };

  // Unified sidebar navigation click handler (close mobile drawer on link click)
  window.handleSidebarNav = function (tabName, event) {
    if (window.innerWidth <= 1024) {
      window.closeMobileSidebar();
    }
  };

  // Update topbar breadcrumb text
  window.updateTopbarBreadcrumb = function (pageName) {
    const el = document.getElementById('topbarCurrentPage');
    if (el && pageName) {
      el.textContent = pageName;
    }
  };

  // Close mobile drawer on ESC key
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      window.closeMobileSidebar();
    }
  });

  // Close mobile drawer when resizing back to desktop
  window.addEventListener('resize', function () {
    if (window.innerWidth > 1024) {
      window.closeMobileSidebar();
    }
  });

  // Run on DOMContentLoaded
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initSidebarState);
  } else {
    initSidebarState();
  }
})();
