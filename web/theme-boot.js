  // Apply the chosen theme before the first paint (no flash of the wrong colors)
  try { const t = localStorage.getItem('theme'); if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t; } catch (e) {}
