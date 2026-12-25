// 全部为内联 SVG，不依赖任何外网图标字体或 CDN。

const ICON_PATHS = {
  upload: (
    <>
      <path d="M12 16V4" />
      <path d="m7 9 5-5 5 5" />
      <path d="M4 16.5v2.2A1.3 1.3 0 0 0 5.3 20h13.4a1.3 1.3 0 0 0 1.3-1.3v-2.2" />
    </>
  ),
  box: (
    <>
      <path d="M21 8.2 12 3 3 8.2v7.6L12 21l9-5.2Z" />
      <path d="m3.3 8.3 8.7 5 8.7-5" />
      <path d="M12 21v-7.7" />
    </>
  ),
  layers: (
    <>
      <path d="m12 3 9 5-9 5-9-5 9-5Z" />
      <path d="m3 12 9 5 9-5" />
      <path d="m3 16 9 5 9-5" />
    </>
  ),
  cube: (
    <>
      <path d="M21 8.2 12 3 3 8.2v7.6L12 21l9-5.2Z" />
      <path d="m3.3 8.3 8.7 5 8.7-5" />
      <path d="M12 21v-7.7" />
      <path d="m7.5 5.7 9 5.1" opacity=".45" />
    </>
  ),
  route: (
    <>
      <circle cx="6" cy="18" r="2.2" />
      <circle cx="18" cy="6" r="2.2" />
      <path d="M8 16.2c3.2-1 2.7-4.3 5-5.4 1.5-.7 2.8-.7 3-2.6" />
      <path d="M4.5 9.5h5" />
      <path d="m7.5 7.5 2 2-2 2" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v11" />
      <path d="m7.5 10.8 4.5 4.5 4.5-4.5" />
      <path d="M4 17.5v1.2A1.3 1.3 0 0 0 5.3 20h13.4a1.3 1.3 0 0 0 1.3-1.3v-1.2" />
    </>
  ),
  plus: (
    <>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </>
  ),
  trash: (
    <>
      <path d="M4 7h16" />
      <path d="M9 7V4.8h6V7" />
      <path d="m6.5 7 .8 12.1A1 1 0 0 0 8.3 20h7.4a1 1 0 0 0 1-.9L17.5 7" />
      <path d="M10 11v5.2M14 11v5.2" />
    </>
  ),
  edit: (
    <>
      <path d="M4 20h4.2L19.4 8.8a2 2 0 0 0 0-2.8l-1.4-1.4a2 2 0 0 0-2.8 0L4 15.8Z" />
      <path d="m13.6 6.2 4.2 4.2" />
    </>
  ),
  check: <path d="m5 12.5 4.4 4.4L19 6.8" />,
  close: (
    <>
      <path d="m6 6 12 12" />
      <path d="M18 6 6 18" />
    </>
  ),
  alert: (
    <>
      <path d="M12 3.8 2.8 19.3h18.4Z" />
      <path d="M12 9.4v4.4" />
      <circle cx="12" cy="16.6" r=".7" fill="currentColor" stroke="none" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.2" />
      <circle cx="12" cy="7.8" r=".7" fill="currentColor" stroke="none" />
    </>
  ),
  play: <path d="M7.5 4.8v14.4L19.2 12Z" />,
  pause: (
    <>
      <path d="M8 5v14M16 5v14" />
    </>
  ),
  prev: (
    <>
      <path d="M6 5v14" />
      <path d="M18 5.5 9 12l9 6.5Z" />
    </>
  ),
  next: (
    <>
      <path d="M18 5v14" />
      <path d="M6 5.5 15 12l-9 6.5Z" />
    </>
  ),
  reset: (
    <>
      <path d="M4.5 10.2A8 8 0 1 1 4 14.5" />
      <path d="M4.5 4.8v5.4H10" />
    </>
  ),
  arrowRight: (
    <>
      <path d="M5 12h14" />
      <path d="m13 6 6 6-6 6" />
    </>
  ),
  arrowLeft: (
    <>
      <path d="M19 12H5" />
      <path d="m11 6-6 6 6 6" />
    </>
  ),
  chevronDown: <path d="m6 9.5 6 6 6-6" />,
  chevronUp: <path d="m6 14.5 6-6 6 6" />,
  refresh: (
    <>
      <path d="M20 7v5h-5" />
      <path d="M4 17v-5h5" />
      <path d="M6.3 8.2A7.2 7.2 0 0 1 19.5 10" />
      <path d="M17.7 15.8A7.2 7.2 0 0 1 4.5 14" />
    </>
  ),
  map: (
    <>
      <path d="M9 4 3.5 6.2v13.3L9 17.3l6 2.2 5.5-2.2V4L15 6.2Z" />
      <path d="M9 4v13.3M15 6.2v13.3" />
    </>
  ),
  list: (
    <>
      <path d="M8 6h12M8 12h12M8 18h12" />
      <circle cx="4" cy="6" r=".8" fill="currentColor" stroke="none" />
      <circle cx="4" cy="12" r=".8" fill="currentColor" stroke="none" />
      <circle cx="4" cy="18" r=".8" fill="currentColor" stroke="none" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="10.2" width="14" height="10" rx="2.2" />
      <path d="M8.2 10V7.8a3.8 3.8 0 0 1 7.6 0V10" />
    </>
  ),
  up: <path d="m6 14.5 6-6 6 6" />,
  down: <path d="m6 9.5 6 6 6-6" />,
  grip: (
    <>
      <circle cx="9" cy="6" r="1" fill="currentColor" stroke="none" />
      <circle cx="15" cy="6" r="1" fill="currentColor" stroke="none" />
      <circle cx="9" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="15" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="9" cy="18" r="1" fill="currentColor" stroke="none" />
      <circle cx="15" cy="18" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  external: (
    <>
      <path d="M13.5 5H19v5.5" />
      <path d="M19 5 11 13" />
      <path d="M10 6.5H6.2A1.2 1.2 0 0 0 5 7.7v10.1A1.2 1.2 0 0 0 6.2 19h10.1a1.2 1.2 0 0 0 1.2-1.2V14" />
    </>
  ),
  file: (
    <>
      <path d="M6 3.5h7.3L18.5 8v12.5H6Z" />
      <path d="M13 3.8V8h5" />
      <path d="M8.8 12.5h6M8.8 16h4.3" />
    </>
  ),
  truck: (
    <>
      <path d="M3 6.5h11v9.8H3Z" />
      <path d="M14 9.5h4l3 3.2v3.6h-7Z" />
      <circle cx="7" cy="18" r="1.8" />
      <circle cx="17.2" cy="18" r="1.8" />
    </>
  ),
  sparkles: (
    <>
      <path d="m12 3 1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6Z" />
      <path d="m18.5 15 .8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8Z" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5.2l3.3 2" />
    </>
  ),
  search: (
    <>
      <circle cx="10.8" cy="10.8" r="6.3" />
      <path d="m15.5 15.5 4.3 4.3" />
    </>
  ),
  eye: (
    <>
      <path d="M2.8 12S6.2 5.8 12 5.8 21.2 12 21.2 12 17.8 18.2 12 18.2 2.8 12 2.8 12Z" />
      <circle cx="12" cy="12" r="2.7" />
    </>
  ),
  target: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <circle cx="12" cy="12" r="4.2" />
      <circle cx="12" cy="12" r=".8" fill="currentColor" stroke="none" />
    </>
  ),
  flag: (
    <>
      <path d="M5.5 21V3.8" />
      <path d="M5.5 4.5c4.6-2.2 8 2.1 13 0v8.7c-5 2.1-8.4-2.2-13 0" />
    </>
  ),
  scissors: (
    <>
      <circle cx="6.5" cy="7" r="2.4" />
      <circle cx="6.5" cy="17" r="2.4" />
      <path d="M8.5 8.5 20 18M8.5 15.5 20 6" />
    </>
  ),
  link: (
    <>
      <path d="M10 13.8a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.6l-1.2 1.2" />
      <path d="M14 10.2a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.6l1.2-1.2" />
    </>
  ),
  chevronRight: <path d="m9.5 6 6 6-6 6" />,
  chevronLeft: <path d="m14.5 6-6 6 6 6" />,
  shield: (
    <>
      <path d="M12 3.2 5 6v5.6c0 4.1 2.8 7.3 7 9.2 4.2-1.9 7-5.1 7-9.2V6Z" />
      <path d="m8.8 12 2.2 2.2 4.3-4.4" />
    </>
  ),
};

export function Icon({ name, size = 18, className = '', strokeWidth = 1.7, title }) {
  const content = ICON_PATHS[name] || ICON_PATHS.info;
  return (
    <svg
      className={`icon ${className}`.trim()}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
      focusable="false"
    >
      {title ? <title>{title}</title> : null}
      {content}
    </svg>
  );
}

export function BrandMark({ size = 46 }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 48 48" width={size * 0.72} height={size * 0.72} fill="none">
        <path d="M8 18.5 24 9l16 9.5v15L24 43 8 33.5Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
        <path d="M8 18.5 24 28l16-9.5M24 28v15" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" opacity=".82" />
        <path d="M15.5 14.2 31.5 23.6v7.2" stroke="#E7B676" strokeWidth="1.7" strokeLinecap="round" />
      </svg>
    </span>
  );
}
