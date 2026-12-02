/** The decision, inked onto the invoice like an AP rubber stamp. */
export default function Stamp({ tone, word, sub, animate }:
  { tone: "green" | "amber" | "red"; word: string; sub?: string; animate: boolean }) {
  return (
    <div className={`stamp stamp-${tone} ${animate ? "stamp-in" : ""}`} role="status">
      <svg width="0" height="0" aria-hidden="true" style={{ position: "absolute" }}>
        <filter id="ink">
          <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="4" result="n" />
          <feColorMatrix in="n" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 -0.9 1.28" result="m" />
          <feComposite in="SourceGraphic" in2="m" operator="in" />
        </filter>
      </svg>
      <div className="stamp-ink">
        <span className="stamp-word">{word}</span>
        {sub && <span className="stamp-sub">{sub}</span>}
      </div>
    </div>
  );
}
