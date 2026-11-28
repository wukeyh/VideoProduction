const timeline = gsap.timeline({ paused: true });
const root = document.getElementById("root");
for (const scene of root.querySelectorAll(".scene")) {
  const start = Number(scene.dataset.start);
  const duration = Number(scene.dataset.duration);
  timeline.fromTo(scene.querySelector("h1"),
    { opacity: 0, y: 36 },
    { opacity: 1, y: 0, duration: 0.55, ease: "power3.out" }, start);
  timeline.fromTo(scene.querySelector(".detail"),
    { opacity: 0, y: 15 },
    { opacity: 1, y: 0, duration: 0.45, ease: "power2.out" }, start + 0.25);
  const cards = scene.querySelectorAll(".step");
  if (cards.length) {
    timeline.fromTo(cards,
      { opacity: 0, y: 30, scale: 0.97 },
      { opacity: 1, y: 0, scale: 1, stagger: 0.12, duration: 0.45, ease: "power3.out" }, start + 0.42);
  }
  const graphic = scene.querySelector(".graphic");
  if (graphic) {
    timeline.fromTo(graphic,
      { opacity: 0, scale: 0.8 },
      { opacity: 1, scale: 1, duration: 0.8, ease: "power2.out" }, start);
    timeline.to(graphic, { rotation: "+=8", duration: Math.max(duration - 0.85, 0.15), ease: "none" }, start + 0.8);
  }
}
timeline.to({}, { duration: Number(root.dataset.duration) }, 0);
window.__timelines = window.__timelines || {};
window.__timelines.main = timeline;
