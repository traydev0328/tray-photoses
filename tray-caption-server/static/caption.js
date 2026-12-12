/* 자막 렌더러: 스타일(JSON) → CSS 변수, 글자 전환 애니메이션, 자동 축소. overlay / settings 공용. */
(function () {
  const FALLBACK = "Pretendard,'Noto Sans KR','Malgun Gothic',sans-serif";
  function rgba(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16 & 255},${n >> 8 & 255},${n & 255},${a})`;
  }
  class Caption {
    constructor(root) {
      this.root = root;
      root.classList.add("cap-root");
      root.innerHTML = '<div class="cap-box off"><div class="cap-accent"></div><div class="cap-inner">' +
        '<div class="cap-text"></div><div class="cap-next"></div></div></div>';
      this.box = root.firstChild;
      this.textEl = root.querySelector(".cap-text");
      this.nextEl = root.querySelector(".cap-next");
      this.style = null; this.shown = ""; this.next = ""; this.hidden = false; this.timer = 0; this.raf = 0;
      this.w = 0; this.h = 0;
      this.ro = new ResizeObserver(() => this.measure());
      this.ro.observe(root);
      this.measure();
    }
    measure() {
      const w = this.root.clientWidth, h = this.root.clientHeight;
      if (!w || !h) return;
      this.w = w; this.h = h;
      const st = this.root.style;
      st.setProperty("--vw", w / 100 + "px"); st.setProperty("--vh", h / 100 + "px");
      st.setProperty("--px", w / 1920 + "px");
      if (this.style) this.setStyle(this.style);   // px 기반 값 재계산
    }
    setStyle(s) {
      this.style = s;
      const r = this.root, st = r.style, px = (this.w || 1920) / 1920, vw = (this.w || 1920) / 100, vh = (this.h || 1080) / 100;
      const set = (k, v) => st.setProperty(k, v);
      const fit = s.mode === "fit";
      r.dataset.pos = s.position; r.dataset.next = s.show_next ? "1" : "0";
      r.style.justifyContent = s.position === "top" ? "flex-start" : s.position === "center" ? "center" : "flex-end";
      r.style.paddingTop = s.position === "top" ? s.offset_vh * vh + "px" : "0";
      r.style.paddingBottom = s.position === "bottom" ? s.offset_vh * vh + "px" : "0";
      const side = (fit || s.width_vw < 100) && s.align !== "center" ? 3 * vw + "px" : "0";
      r.style.alignItems = fit || s.width_vw < 100
        ? (s.align === "left" ? "flex-start" : s.align === "right" ? "flex-end" : "center") : "stretch";
      r.style.paddingLeft = s.align === "left" ? side : "0"; r.style.paddingRight = s.align === "right" ? side : "0";
      set("--c-w", fit ? "fit-content" : s.width_vw + "%");
      this.box.style.maxWidth = s.width_vw + "%";
      set("--c-bg", this.bg(s));
      set("--c-bw", s.border_px * px + "px"); set("--c-bc", rgba(s.border_color, s.border_opacity));
      set("--c-r", s.radius_vw * vw + "px"); set("--c-minh", s.min_height_vh * vh + "px");
      set("--c-blur", s.blur_px > 0 ? `blur(${s.blur_px * px}px)` : "none");
      set("--c-acc", s.accent_px * px + "px"); set("--c-accc", s.accent_color);
      set("--c-px", s.pad_x_vw * vw + "px"); set("--c-py", s.pad_y_vh * vh + "px");
      set("--c-ff", s.font_family + "," + FALLBACK); set("--c-fs", s.font_size_vw); set("--c-fw", s.font_weight);
      set("--c-tc", s.text_color); set("--c-lh", s.line_height); set("--c-ls", s.letter_spacing_em + "em");
      set("--c-ta", s.align); set("--c-nr", s.next_size_ratio); set("--c-no", s.next_opacity);
      set("--c-ts", this.shadow(s, px));
      set("--ad", s.anim === "none" ? "0s" : s.anim_ms + "ms"); set("--slide", 2.4 * vh + "px");
      this.box.dataset.a = this.textEl.dataset.a = s.anim;
      this.fit();
    }
    bg(s) {
      if (s.bg_opacity <= 0) return "transparent";
      if (s.bg_gradient) {
        const dir = s.position === "top" ? "to bottom" : "to top";
        return `linear-gradient(${dir},${rgba(s.bg_color, s.bg_opacity)} 0%,${rgba(s.bg_color, s.bg_opacity * .6)} 55%,${rgba(s.bg_color, 0)} 100%)`;
      }
      return rgba(s.bg_color, s.bg_opacity);
    }
    shadow(s, px) {
      const parts = [];
      if (s.stroke_px > 0) {                       // 외곽선: 16방향 그림자 (모든 브라우저/OBS 호환)
        const r = s.stroke_px * px;
        for (let i = 0; i < 16; i++) { const a = i * Math.PI / 8; parts.push(`${(Math.cos(a) * r).toFixed(2)}px ${(Math.sin(a) * r).toFixed(2)}px 0 ${s.stroke_color}`); }
      }
      if (s.glow_px > 0) parts.push(`0 0 ${s.glow_px * px}px ${s.glow_color}`, `0 0 ${s.glow_px * px * 2}px ${rgba(s.glow_color, .6)}`);
      if (s.shadow_opacity > 0) parts.push(`0 ${s.shadow_y_px * px}px ${s.shadow_blur_px * px}px ${rgba(s.shadow_color, s.shadow_opacity)}`);
      return parts.length ? parts.join(",") : "none";
    }
    fit() {                                        // 박스 최대 높이를 넘으면 글자를 줄여 맞춘다 (측정 1~3회)
      const s = this.style; if (!s || !this.h) return;
      cancelAnimationFrame(this.raf);
      this.raf = requestAnimationFrame(() => {
        const st = this.root.style; st.setProperty("--scale", "1");
        if (!s.auto_shrink || !this.shown) return;
        const vh = this.h / 100, avail = s.max_height_vh * vh - 2 * s.pad_y_vh * vh - s.border_px * 2;
        let scale = 1;
        for (let i = 0; i < 3; i++) {
          const need = this.textEl.scrollHeight + (this.nextEl.classList.contains("has") && s.show_next ? this.nextEl.offsetHeight : 0);
          if (need <= avail + 1 || scale <= s.min_scale) break;
          scale = Math.max(s.min_scale, scale * avail / need * .98);
          st.setProperty("--scale", scale.toFixed(3));
        }
      });
    }
    update(text, next, hidden) {
      text = text || ""; next = next || "";
      if (next !== this.next) {
        this.next = next; this.nextEl.textContent = next; this.nextEl.classList.toggle("has", !!next);
      }
      this.hidden = !!hidden;
      if (text !== this.shown) this.swap(text); else this.fit();
      this.box.classList.toggle("off", this.hidden || !this.shown);
    }
    swap(t) {
      clearTimeout(this.timer);
      const ms = this.style && this.style.anim !== "none" ? this.style.anim_ms * 0.5 : 0;
      const apply = () => { this.shown = t; this.textEl.textContent = t; this.textEl.classList.remove("out");
        this.box.classList.toggle("off", this.hidden || !t); this.fit(); };
      if (this.shown && t && ms > 0) { this.textEl.classList.add("out"); this.timer = setTimeout(apply, ms); }
      else apply();
    }
  }
  window.Caption = Caption;
})();
