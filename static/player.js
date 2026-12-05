const video = document.querySelector("video");
const overlay = document.querySelector("#boxes");
const events = JSON.parse(document.querySelector("#events").textContent);
let drawnOffset = null;

function draw(position) {
  let offset = null;
  for (const event of events) {
    if (event.offset > position + 0.03) break;
    offset = event.offset;
  }
  if (offset !== null && position - offset > 0.55) offset = null;
  if (offset === drawnOffset) return;
  drawnOffset = offset;
  overlay.replaceChildren();
  if (offset === null) return;
  for (const event of events.filter(event => event.offset === offset)) {
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("x", event.x0 * 1000);
    rect.setAttribute("y", event.y0 * 1000);
    rect.setAttribute("width", (event.x1 - event.x0) * 1000);
    rect.setAttribute("height", (event.y1 - event.y0) * 1000);
    overlay.append(rect);
  }
}

for (const button of document.querySelectorAll("[data-offset]")) {
  button.addEventListener("click", () => {
    video.currentTime = Number(button.dataset.offset);
    draw(video.currentTime);
    video.scrollIntoView({block: "nearest"});
  });
}
for (const event of ["loadedmetadata", "timeupdate", "seeked"]) {
  video.addEventListener(event, () => draw(video.currentTime));
}
