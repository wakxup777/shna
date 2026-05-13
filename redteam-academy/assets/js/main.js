/* =========================================================
   RedTeam Academy — interactive scripts
   ========================================================= */
(() => {
  'use strict';

  /* ---------- Helpers ---------- */
  const $  = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  /* ---------- Year ---------- */
  const yearEl = $('#year');
  if (yearEl) yearEl.textContent = new Date().getFullYear();

  /* ---------- Mobile menu ---------- */
  const toggle = $('#menu-toggle');
  const nav    = $('#primary-nav');
  if (toggle && nav) {
    toggle.addEventListener('click', () => {
      const open = nav.classList.toggle('open');
      toggle.classList.toggle('open', open);
      toggle.setAttribute('aria-expanded', String(open));
    });
    $$('a', nav).forEach(a => a.addEventListener('click', () => {
      nav.classList.remove('open');
      toggle.classList.remove('open');
      toggle.setAttribute('aria-expanded', 'false');
    }));
  }

  /* ---------- Typewriter (hero) ---------- */
  const typedEl = $('#typed');
  if (typedEl) {
    const phrases = [
      'sudo become_redteam',
      './exploit --target=infra',
      'whoami → ethical hacker',
      'nmap -sS the.world',
      'git clone your_career.git',
    ];
    let pi = 0, ci = 0, deleting = false;

    const tick = () => {
      const phrase = phrases[pi];
      if (!deleting) {
        typedEl.textContent = phrase.slice(0, ++ci);
        if (ci === phrase.length) { deleting = true; setTimeout(tick, 1600); return; }
      } else {
        typedEl.textContent = phrase.slice(0, --ci);
        if (ci === 0) { deleting = false; pi = (pi + 1) % phrases.length; }
      }
      setTimeout(tick, deleting ? 35 : 70);
    };
    tick();
  }

  /* ---------- Matrix rain background ---------- */
  const canvas = $('#matrix-bg');
  if (canvas && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const ctx = canvas.getContext('2d');
    let w, h, cols, drops;
    const chars = 'ｦｱｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾂﾃﾅﾆﾇﾈﾊﾋﾎﾏﾐﾑﾒﾓﾔﾕﾗﾘﾜ0123456789ABCDEF#$%&'.split('');
    const fontSize = 14;

    const resize = () => {
      w = canvas.width  = window.innerWidth;
      h = canvas.height = window.innerHeight;
      cols  = Math.floor(w / fontSize);
      drops = Array(cols).fill(1).map(() => Math.random() * -50);
    };

    const draw = () => {
      ctx.fillStyle = 'rgba(7,9,10,0.08)';
      ctx.fillRect(0, 0, w, h);
      ctx.font = `${fontSize}px JetBrains Mono, monospace`;

      for (let i = 0; i < cols; i++) {
        const ch = chars[Math.floor(Math.random() * chars.length)];
        const x = i * fontSize;
        const y = drops[i] * fontSize;
        // head bright, trail dim
        ctx.fillStyle = Math.random() > 0.975 ? '#ffffff' : '#00ff88';
        ctx.fillText(ch, x, y);
        if (y > h && Math.random() > 0.975) drops[i] = 0;
        drops[i]++;
      }
    };

    resize();
    window.addEventListener('resize', resize);
    setInterval(draw, 55);
  }

  /* ---------- Sticky header shadow ---------- */
  const header = $('#site-header');
  const onScroll = () => {
    if (!header) return;
    header.style.borderBottomColor =
      window.scrollY > 8 ? 'var(--line-strong)' : 'var(--line)';
    header.style.boxShadow =
      window.scrollY > 8 ? '0 6px 24px rgba(0,0,0,.4)' : 'none';
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  /* ---------- FAQ — keep only one open (optional UX) ---------- */
  $$('.faq details').forEach(d => {
    d.addEventListener('toggle', () => {
      if (d.open) {
        $$('.faq details').forEach(o => { if (o !== d) o.open = false; });
      }
    });
  });

  /* ---------- Form (demo handler) ---------- */
  const form = $('#enroll-form');
  const note = $('#form-note');
  if (form && note) {
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      note.classList.remove('error');

      const name  = $('#name').value.trim();
      const email = $('#email').value.trim();

      if (!name || !email) {
        note.textContent = '[!] xəta: ad və email tələb olunur.';
        note.classList.add('error');
        return;
      }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        note.textContent = '[!] xəta: email formatı düzgün deyil.';
        note.classList.add('error');
        return;
      }

      // simulated submission
      note.textContent = '[*] göndərilir';
      let dots = 0;
      const tick = setInterval(() => {
        dots = (dots + 1) % 4;
        note.textContent = '[*] göndərilir' + '.'.repeat(dots);
      }, 220);

      setTimeout(() => {
        clearInterval(tick);
        note.textContent =
          '[+] uğurlu — 24 saat ərzində səninlə əlaqə saxlayacağıq, ' + name.split(' ')[0] + '.';
        form.reset();
      }, 1400);
    });
  }
})();
