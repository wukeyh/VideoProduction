const timeline = gsap.timeline({ paused: true });
const root = document.getElementById("root");
const paceSpeed = { fast: 0.75, normal: 1, slow: 1.3 };

for (const scene of root.querySelectorAll(".scene")) {
  const start = Number(scene.dataset.start);
  const duration = Number(scene.dataset.duration);
  const speed = paceSpeed[scene.dataset.pace] ?? 1;
  const inner = scene.querySelector(".scene-inner");
  const media = Array.from(root.querySelectorAll("[data-scene]")).filter(clip => clip.dataset.scene === scene.id);
  const entrance = Math.min(0.55 * speed, duration * 0.28);
  const detailStart = start + Math.min(0.25 * speed, duration * 0.12);
  const revealStart = start + Math.min(0.42 * speed, duration * 0.21);
  const revealDuration = Math.min(0.55 * speed, duration * 0.32);

  timeline.fromTo(scene.querySelector("h1"),
    { opacity: 0, y: 36 },
    { opacity: 1, y: 0, duration: entrance, ease: "power3.out" }, start);
  timeline.fromTo(scene.querySelector(".detail"),
    { opacity: 0, y: 15 },
    { opacity: 1, y: 0, duration: entrance, ease: "power2.out" }, detailStart);

  const reveals = scene.querySelectorAll(".step, .event, .compare-card, .feature, .quotation");
  if (reveals.length) {
    timeline.fromTo(reveals,
      { opacity: 0, y: 22 },
      { opacity: 1, y: 0, duration: revealDuration,
        stagger: Math.min(0.12 * speed, duration * 0.3 / reveals.length),
        ease: "power3.out" }, revealStart);
  }

  const eventTrack = scene.querySelector(".event-track");
  if (eventTrack) {
    const vertical = window.innerWidth <= window.innerHeight;
    const scale = vertical ? { scaleY: 0 } : { scaleX: 0 };
    timeline.fromTo(eventTrack, scale, {
      scaleX: 1, scaleY: 1, duration: Math.min(duration * 0.55, 1.3 * speed), ease: "power2.out"
    }, revealStart);
  }

  const bars = scene.querySelectorAll(".bar-fill");
  if (bars.length) {
    timeline.fromTo(bars, { scaleY: 0 }, {
      scaleY: 1, duration: Math.min(duration * 0.5, 1.1 * speed),
      stagger: Math.min(0.09 * speed, duration * 0.13 / bars.length), ease: "power3.out"
    }, revealStart);
  }

  const line = scene.querySelector(".line-series");
  if (line) {
    const lineDuration = Math.min(duration * 0.55, 1.4 * speed);
    timeline.fromTo(line, { strokeDashoffset: 1 }, {
      strokeDashoffset: 0, duration: lineDuration, ease: "power2.inOut"
    }, revealStart);
    const marks = scene.querySelectorAll(".line-mark");
    timeline.fromTo(marks, { opacity: 0 }, {
      opacity: 1, duration: Math.min(0.28 * speed, duration * 0.15),
      stagger: lineDuration / Math.max(marks.length - 1, 1)
    }, revealStart);
  }

  const metric = scene.querySelector(".metric-value");
  if (metric) {
    const finalValue = Number(metric.dataset.value);
    const precision = Number(metric.dataset.precision);
    const format = new Intl.NumberFormat("en-US", { maximumFractionDigits: precision });
    const state = { value: 0 };
    timeline.fromTo(state, { value: 0 }, {
      value: finalValue,
      duration: Math.min(duration * 0.62, 1.8 * speed),
      ease: "power2.out",
      onUpdate: () => {
        metric.textContent = state.value === finalValue ? metric.dataset.final : format.format(state.value);
      },
    }, revealStart);
  }

  const graphic = scene.querySelector(".graphic");
  if (graphic) {
    timeline.fromTo(graphic, { opacity: 0, scale: 0.8 }, {
      opacity: 1, scale: 1, duration: entrance, ease: "power2.out"
    }, start);
    timeline.to(graphic, { rotation: "+=8", duration: Math.max(duration - entrance, 0.01), ease: "none" }, start + entrance);
  }

  for (const clip of media) {
    const image = clip.querySelector(".motion-image");
    if (!image) continue;
    const motions = {
      zoom_in: [{ scale: 1 }, { scale: 1.12 }],
      zoom_out: [{ scale: 1.12 }, { scale: 1 }],
      pan_left: [{ scale: 1.14, xPercent: 4 }, { scale: 1.14, xPercent: -4 }],
      pan_right: [{ scale: 1.14, xPercent: -4 }, { scale: 1.14, xPercent: 4 }],
    };
    const motion = motions[clip.dataset.motion];
    if (motion) {
      timeline.fromTo(image, motion[0], { ...motion[1], duration, ease: "none" }, start);
    }
  }

  if (scene.dataset.transition !== "cut") {
    const surfaces = [inner, ...media];
    const transitionDuration = Math.min(0.3 * speed, duration * 0.18);
    const slide = scene.dataset.transition === "slide";
    timeline.fromTo(surfaces,
      slide ? { xPercent: 4, opacity: 0 } : { opacity: 0 },
      { xPercent: 0, opacity: 1, duration: transitionDuration, ease: "power2.out" }, start);
    timeline.to(surfaces,
      { ...(slide ? { xPercent: -4 } : {}), opacity: 0, duration: transitionDuration },
      start + duration - transitionDuration);
  }
}
timeline.to({}, { duration: Number(root.dataset.duration) }, 0);
window.__timelines = window.__timelines || {};
window.__timelines.main = timeline;
