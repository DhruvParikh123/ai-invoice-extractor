/**
 * AI Invoice Assistant - Authentication UI Interactions
 */

document.addEventListener('DOMContentLoaded', () => {
  // 1. Password Visibility Toggle
  const passwordInput = document.getElementById('id_password');
  const toggleBtn = document.getElementById('btn_toggle_password');
  const eyeIcon = document.getElementById('icon_eye');
  const eyeOffIcon = document.getElementById('icon_eye_off');

  if (toggleBtn && passwordInput) {
    toggleBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const isPassword = passwordInput.type === 'password';
      passwordInput.type = isPassword ? 'text' : 'password';
      
      if (eyeIcon && eyeOffIcon) {
        eyeIcon.style.display = isPassword ? 'none' : 'block';
        eyeOffIcon.style.display = isPassword ? 'block' : 'none';
      }
      passwordInput.focus();
    });
  }

  // 2. Mouse Ambient Spotlight Effect
  const spotlight = document.querySelector('.mouse-spotlight');
  if (spotlight) {
    window.addEventListener('mousemove', (e) => {
      requestAnimationFrame(() => {
        spotlight.style.left = `${e.clientX}px`;
        spotlight.style.top = `${e.clientY}px`;
      });
    });
  }

  // 3. Quick-fill Demo Account Credentials
  const usernameInput = document.getElementById('id_username');
  const demoChips = document.querySelectorAll('.demo-chip');

  demoChips.forEach(chip => {
    chip.addEventListener('click', () => {
      const user = chip.getAttribute('data-user');
      const pass = chip.getAttribute('data-pass');

      if (usernameInput && passwordInput) {
        usernameInput.value = user;
        passwordInput.value = pass;

        // Visual flash indication
        [usernameInput, passwordInput].forEach(inp => {
          inp.style.borderColor = '#10b981';
          inp.style.boxShadow = '0 0 0 4px rgba(16, 185, 129, 0.25)';
          setTimeout(() => {
            inp.style.borderColor = '';
            inp.style.boxShadow = '';
          }, 600);
        });

        passwordInput.focus();
      }
    });
  });

  // 4. Form Submit Loading State
  const loginForm = document.getElementById('auth_login_form');
  const submitBtn = document.getElementById('btn_submit_login');

  if (loginForm && submitBtn) {
    loginForm.addEventListener('submit', () => {
      if (usernameInput.value.trim() && passwordInput.value.trim()) {
        submitBtn.classList.add('loading');
      }
    });
  }

  // 5. Simulated Live OCR Cycling in Showcase Card
  const mockAmounts = ['$14,850.00', '$3,240.50', '$8,920.00', '$27,410.75'];
  const mockVendors = ['Apex Cloud Services', 'Quantum Dynamics', 'Nova Logistics', 'Starlight Data'];
  const mockInvNos = ['INV-2026-9042', 'INV-2026-4819', 'INV-2026-1184', 'INV-2026-7730'];

  const valVendor = document.getElementById('mock_vendor');
  const valInvNo = document.getElementById('mock_inv_no');
  const valTotal = document.getElementById('mock_total');

  let cycleIdx = 0;
  if (valVendor && valInvNo && valTotal) {
    setInterval(() => {
      cycleIdx = (cycleIdx + 1) % mockAmounts.length;
      valVendor.style.opacity = '0.3';
      valInvNo.style.opacity = '0.3';
      valTotal.style.opacity = '0.3';

      setTimeout(() => {
        valVendor.textContent = mockVendors[cycleIdx];
        valInvNo.textContent = mockInvNos[cycleIdx];
        valTotal.textContent = mockAmounts[cycleIdx];

        valVendor.style.opacity = '1';
        valInvNo.style.opacity = '1';
        valTotal.style.opacity = '1';
      }, 300);
    }, 4500);
  }
});
