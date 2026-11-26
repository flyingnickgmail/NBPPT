/* Shared report palette. Supports optional brand override tokens from Asset Hub. */
window.ReportBrand = (() => {
  const freeze = value => Object.freeze(value);
  const override = (typeof window !== 'undefined' && window.ReportBrandOverride) || null;
  const light = freeze({
    paper: (override && override.is_light !== false && override.bg) || '#F6F5F1',
    surface: (override && override.is_light !== false && override.surface) || '#FFFDF9',
    ink: (override && override.is_light !== false && override.text) || '#242522',
    muted: (override && override.is_light !== false && override.muted) || '#68645D',
    line: (override && override.is_light !== false && override.border) || '#D5CFC5',
    soft: (override && override.is_light !== false && override.soft) || '#EDE8DF',
    accent: (override && override.primary) || '#A34F2D',
    negative: '#A53D32'
  });
  const dark = freeze({
    paper: (override && override.is_light === false && override.bg) || '#1B1A18',
    surface: (override && override.is_light === false && override.surface) || '#24221F',
    ink: (override && override.is_light === false && override.text) || '#F6F5F1',
    muted: (override && override.is_light === false && override.muted) || '#C8C1B7',
    line: (override && override.is_light === false && override.border) || '#514B43',
    soft: (override && override.is_light === false && override.soft) || '#302D29',
    accent: (override && override.is_light === false && override.primary) || (override && override.primary ? '#5B8FF9' : '#E6A07E'),
    negative: '#F09A8B'
  });
  const tones = freeze({
    ink: freeze([36, 37, 34]),
    accent: freeze([163, 79, 45]),
    silver: freeze([148, 143, 134]),
    chalk: freeze([246, 245, 241]),
    copper: freeze([163, 79, 45])
  });
  const nightTones = freeze({
    ink: freeze([162, 157, 147]),
    accent: freeze([200, 131, 98]),
    silver: freeze([177, 172, 165]),
    chalk: freeze([221, 215, 204]),
    copper: freeze([200, 131, 98])
  });
  const chartColors = freeze(['var(--accent)', 'var(--ink)', 'var(--muted)', '#C98261', '#A99E90']);
  const currentPalette = (night = false) => (night ? dark : light);
  const apply = (root, night = false) => {
    if (!root || !root.style) return;
    Object.entries(currentPalette(night)).forEach(([key, value]) => root.style.setProperty('--' + key, value));
  };
  const wordmark = (override && override.brand_tag) || '友车科技 / 研究报告';
  return freeze({ wordmark, light, dark, tones, nightTones, chartColors, currentPalette, apply });
})();
