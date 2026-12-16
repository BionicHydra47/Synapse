(() => {
  const root = document.documentElement;
  if (!root.hasAttribute('data-synapse-launch')) return;
  root.removeAttribute('data-synapse-launch');

  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  if (reduced.matches) return;

  const duration = 3000;
  const scene = document.createElement('div');
  scene.id = 'synapse-launch';
  scene.style.setProperty('--opening-duration', duration + 'ms');
  scene.setAttribute('aria-hidden', 'true');
  scene.innerHTML = `
    <div class="opening">
      <div class="confluence"></div>
      <div class="inscription">
        <div lang="en">Models evolve. <span><em>Synapse</em> evolves </span><span>with them.</span></div>
        <div lang="zh-CN">模型不断进化，而 Synapse <span>学习如何与每一代智能共同进化。</span></div>
      </div>
    </div>`;
  const attached = performance.now();
  document.body.append(scene);
  const lifetime = new AbortController();
  const {signal} = lifetime;
  let align;
  let timer = setTimeout(finish, 1800); // Abandon the opening if no paint is reported.
  function finish() {
    clearTimeout(timer);
    clearTimeout(align);
    lifetime.abort();
    scene.remove();
  }
  const style = getComputedStyle(scene);
  if (style.position !== 'fixed' || !style.getPropertyValue('--canvas')) return finish();
  scene.addEventListener('error', finish, {capture:true, signal});
  reduced.addEventListener('change', finish, {signal});
  addEventListener('keydown', event => {
    // Enter can otherwise submit a restored draft before the user has seen it.
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      event.stopPropagation();
      // Holding the skip key generates further keydowns after the layer is gone.
      const held = new AbortController();
      const release = () => held.abort();
      addEventListener('keydown', key => {
        if (key.key !== 'Enter') return;
        if (!key.repeat) return release();
        key.preventDefault();
        key.stopPropagation();
      }, {capture:true, signal:held.signal});
      addEventListener('keyup', key => {
        if (key.key === 'Enter') release();
      }, {capture:true, signal:held.signal});
      addEventListener('blur', release, {signal:held.signal});
    }
    finish();
  }, {capture:true, signal});
  for (const event of ['compositionstart', 'beforeinput', 'input', 'pagehide']) {
    addEventListener(event, finish, {capture:true, signal});
  }
  // A click on the opening must not activate a button hidden beneath it.
  function skipPointer(event) {
    event.preventDefault();
    finish();
  }
  scene.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'touch') skipPointer(event);
  }, {signal});
  // Cancelling pointerdown alone still allows a synthetic click at the tap position.
  scene.addEventListener('touchstart', skipPointer, {passive:false, signal});
  import('./fibres.js').then(({engraving}) => {
    if (signal.aborted) return;
    const art = engraving();
    for (const band of art.querySelectorAll('.filaments')) {
      Array.from(band.children).forEach((path, i) => path.style.setProperty('--strand', i));
    }
    scene.querySelector('.confluence').append(art);
  }).catch(finish);

  // The empty workspace owns a static copy. Align before the crossfade so
  // the same lines stay visible. With a draft or a conversation, just fade.
  function settle() {
    const target = document.querySelector('.conversation figure:not(.faded) svg')?.getBoundingClientRect();
    const drawing = scene.querySelector('.confluence');
    const from = drawing.getBoundingClientRect();
    const end = {};
    if (target?.width && from.width) {
      end.transform = `translate(${target.x-from.x}px, ${target.y-from.y}px) scale(${target.width/from.width})`;
      addEventListener('resize', finish, {signal});
    } else end.opacity = 0;
    drawing.animate([{}, end], {duration:duration*.16, easing:'cubic-bezier(.42,0,.22,1)', fill:'forwards'});
  }

  // WebView2 can run the document hundreds of milliseconds before its first paint.
  // Start the visual clock then, with editing and skipping already available.
  const paint = new PerformanceObserver(entries => {
    paint.disconnect();
    if (signal.aborted) return;
    clearTimeout(timer);
    // Delivery can lag behind the painted frame. Catch up only through the reveal,
    // preserving the reading interval even when the renderer was briefly busy.
    const first = Math.max(attached, entries.getEntries()[0].startTime);
    const elapsed = Math.min(150, Math.max(0, performance.now() - first));
    align = setTimeout(settle, duration * .72 - elapsed);
    timer = setTimeout(finish, duration - elapsed);
    scene.classList.add('playing');
    for (const animation of scene.getAnimations({subtree:true})) animation.currentTime = elapsed;
  });
  signal.addEventListener('abort', () => paint.disconnect());
  paint.observe({type:'paint', buffered:true});
})();
