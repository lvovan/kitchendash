// Demo temperature scale, shared by both mockups; no live data or external requests.
const screen = document.querySelector(".family-refresh");
const temperature = Number(screen.dataset.temperature);
const stops = screen.classList.contains("day")
  ? [[-10, [27, 99, 154]], [10, [18, 111, 137]], [25, [135, 81, 11]], [40, [181, 46, 58]]]
  : [[-10, [114, 182, 255]], [10, [84, 204, 232]], [25, [243, 189, 99]], [40, [255, 118, 125]]];
const clamped = Math.max(-10, Math.min(40, temperature));
const upper = stops.findIndex(([limit]) => clamped <= limit);
const [lowTemperature, lowColor] = stops[Math.max(0, upper - 1)];
const [highTemperature, highColor] = stops[Math.max(0, upper)];
const fraction = highTemperature === lowTemperature ? 0 : (clamped - lowTemperature) / (highTemperature - lowTemperature);
const color = lowColor.map((channel, i) => Math.round(channel + fraction * (highColor[i] - channel)));
screen.style.setProperty("--temperature", `rgb(${color.join(",")})`);
screen.style.setProperty("--temperature-position", `${(clamped + 10) * 2}%`);
