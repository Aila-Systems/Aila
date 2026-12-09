import { attachAilaPointer, loadAilaModule, PointerKind } from "/aila-browser.mjs";

const workspace = document.querySelector("main");
const cards = [
    { id: 1n, x: 20n, y: 20n, element: workspace.children[0] },
    { id: 2n, x: 90n, y: 60n, element: workspace.children[1] },
];
let active = 2n;
let captured = 0n;
let pendingFrame = 0;

const { dragFocus, dragCapture, dragOffset } = await loadAilaModule("/drag.wasm");

function paint() {
    for (const card of cards) {
        card.element.style.transform = `translate(${card.x}px, ${card.y}px)`;
        card.element.style.zIndex = card.id === active ? "2" : "1";
    }
    workspace.dataset.state = [active, captured, ...cards.flatMap(({ x, y }) => [x, y])].join(" ");
    pendingFrame = 0;
}

const pointer = attachAilaPointer(workspace, (event) => {
    const kind = BigInt(event.kind);
    const target = BigInt(event.target);
    if (event.kind === PointerKind.Down && captured !== 0n) return false;
    active = dragFocus(kind, target, active);
    captured = dragCapture(kind, target, captured);
    for (const card of cards) {
        card.x = dragOffset(kind, captured, card.id, card.x, BigInt(event.dx), 220n);
        card.y = dragOffset(kind, captured, card.id, card.y, BigInt(event.dy), 130n);
    }
    if (!pendingFrame) pendingFrame = requestAnimationFrame(paint);
    return event.kind === PointerKind.Down && captured === target;
});

document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") pointer.cancel();
});
window.addEventListener("pagehide", () => pointer.close(), { once: true });
paint();
