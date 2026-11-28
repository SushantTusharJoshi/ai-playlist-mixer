// Small inline SVG icons. They draw in currentColor, so they follow the text colour
// of whatever holds them and look the same on every OS (emoji glyphs do not).
// Decorative by default: the button or label around them carries the accessible name.

type IconProps = { size?: number; className?: string };

export function PlayIcon({ size = 14, className = '' }: IconProps) {
  return (
    <svg className={`icon ${className}`.trim()} viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M7 4v16l13-8z" />
    </svg>
  );
}

// The app mark: two beamed eighth notes, used on the landing page in place of an emoji.
export function NoteMark({ size = 52, className = '' }: IconProps) {
  return (
    <svg className={`icon ${className}`.trim()} viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M9 3.5 21 1v14.5a3 3 0 1 1-2-2.83V5.6L11 7.3v10.2a3 3 0 1 1-2-2.83z" />
    </svg>
  );
}
