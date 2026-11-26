/* Dual-mode player: switch offline interactive HTML reports into 16:9 widescreen presentation mode. */
window.ReportPresentation = (() => {
  function mount(data, target, actions, helpers) {
    const r = data.report;
    const el = (tag, cls, text) => {
      const n = document.createElement(tag);
      if (cls) n.className = cls;
      if (text !== undefined) n.textContent = text;
      return n;
    };

    const trigger = el('button', 'present-trigger', '全屏路演');
    trigger.type = 'button';
    actions.prepend(trigger);

    const overlay = el('div', 'present-overlay');
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', '全屏路演模式');
    overlay.hidden = true;

    const top = el('div', 'present-top');
    const brandSpan = el('span', 'present-brand', window.ReportBrand?.wordmark || r.title);
    const pager = el('span', 'present-pager', '1 / 1');
    const topRight = el('div', 'present-controls');
    const btnNotes = el('button', 'present-btn', '演讲话术 (S)');
    const btnClose = el('button', 'present-btn', '退出阅读 (Esc)');
    btnNotes.type = btnClose.type = 'button';
    topRight.append(btnNotes, btnClose);
    top.append(brandSpan, pager, topRight);

    const stage = el('div', 'present-stage');
    const notesBox = el('aside', 'present-notes');
    notesBox.hidden = true;

    const foot = el('div', 'present-foot');
    const btnPrev = el('button', 'present-btn', '← 上一页');
    const btnNext = el('button', 'present-btn', '下一页 →');
    btnPrev.type = btnNext.type = 'button';
    const hint = el('span', 'present-hint', '方向键 / 空格翻页 · S 演讲话术 · Esc 退出');
    foot.append(btnPrev, hint, btnNext);

    overlay.append(top, stage, notesBox, foot);
    target.append(overlay);

    const slides = [{ kind: 'cover' }];
    (r.sections || []).forEach((sec, idx) => slides.push({ kind: 'section', sec, idx }));
    slides.push({ kind: 'sources' });

    let current = 0;
    let showNotes = false;

    const renderSlide = () => {
      stage.replaceChildren();
      const slide = slides[current];
      pager.textContent = `${current + 1} / ${slides.length}`;
      btnPrev.disabled = current === 0;
      btnNext.disabled = current === slides.length - 1;

      const frame = el('div', 'present-slide');
      if (slide.kind === 'cover') {
        frame.append(el('p', 'eyebrow', '全屏路演 · 汇报封面'), el('h2', 'present-h1', r.title));
        if (r.subtitle) frame.append(el('p', 'present-sub', r.subtitle));
        if (r.summary) frame.append(el('p', 'present-lede', r.summary));
        if (r.metrics && r.metrics.length) {
          const kpis = el('div', 'present-kpis');
          r.metrics.slice(0, 3).forEach(m => {
            const card = el('button', 'present-kpi');
            card.type = 'button';
            card.append(el('strong', '', m.value), el('span', '', m.label + ' ↗'));
            card.onclick = () => helpers.evidence(m.label, m.value, m.quote, m.source_ids || []);
            kpis.append(card);
          });
          frame.append(kpis);
        }
        notesBox.textContent = r.summary || '开场先对齐本次汇报的核心问题、观察样本与结论边界。';
      } else if (slide.kind === 'section') {
        const s = slide.sec;
        frame.append(el('p', 'eyebrow', `第 ${String(slide.idx + 1).padStart(2, '0')} 页 · ${s.label || '核心论点'}`));
        frame.append(el('h2', 'present-h2', s.title));
        const body = el('div', 'present-split');
        const left = el('div', 'present-copy');
        if (s.bullets && s.bullets.length) {
          const ul = el('ul', 'present-bullets');
          s.bullets.slice(0, 5).forEach(b => ul.append(el('li', '', b)));
          left.append(ul);
        } else if (s.paragraphs && s.paragraphs.length) {
          s.paragraphs.slice(0, 2).forEach(p => left.append(el('p', '', p)));
        }
        body.append(left);

        const fig = helpers.renderPrimaryVisual?.(s);
        if (fig) {
          const right = el('div', 'present-visual');
          right.append(fig);
          body.append(right);
        }
        frame.append(body);
        notesBox.textContent = (s.paragraphs && s.paragraphs.join('\n\n')) || (s.bullets || []).join('；');
      } else {
        frame.append(el('p', 'eyebrow', '边界与依据'), el('h2', 'present-h2', '材料来源与口径声明'));
        const list = el('ul', 'present-bullets');
        (r.sources || []).slice(0, 6).forEach(src => {
          list.append(el('li', '', `${src.id || ''} ${src.label}${src.date ? '（' + src.date + '）' : ''}`));
        });
        if (!r.sources || !r.sources.length) list.append(el('li', '', '本报告全部数字与观点源自用户提交原材料。'));
        frame.append(list);
        notesBox.textContent = '结束前再次明确未披露指标与建议项边界，确保决策口径对齐。';
      }

      stage.append(frame);
      helpers.chartMotion?.replay?.(frame);
    };

    const open = () => {
      current = 0;
      overlay.hidden = false;
      document.body.style.overflow = 'hidden';
      renderSlide();
    };
    const close = () => {
      overlay.hidden = true;
      document.body.style.overflow = '';
    };
    const step = delta => {
      const next = Math.max(0, Math.min(slides.length - 1, current + delta));
      if (next !== current) { current = next; renderSlide(); }
    };

    trigger.onclick = open;
    btnClose.onclick = close;
    btnPrev.onclick = () => step(-1);
    btnNext.onclick = () => step(1);
    btnNotes.onclick = () => {
      showNotes = !showNotes;
      notesBox.hidden = !showNotes;
      btnNotes.setAttribute('aria-pressed', String(showNotes));
    };

    window.addEventListener('keydown', e => {
      if (overlay.hidden) return;
      if (document.activeElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) return;
      if (e.key === 'Escape') close();
      else if (e.key === 'ArrowRight' || e.key === ' ') { e.preventDefault(); step(1); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
      else if (e.key.toLowerCase() === 's') btnNotes.click();
    });
  }

  return { mount };
})();
