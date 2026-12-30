/** The product in one picture: a route, what gets in its way, and the way around it. */
export function SeaChart() {
  const soundings = [
    [96, 118, 42], [212, 92, 37], [330, 150, 51], [452, 96, 48], [118, 262, 33], [262, 246, 45],
    [560, 186, 28], [430, 292, 57], [90, 420, 26], [206, 398, 39], [340, 452, 62], [520, 430, 44],
    [150, 566, 31], [300, 590, 54], [470, 566, 49], [610, 556, 35], [232, 720, 40], [390, 704, 46],
    [548, 690, 38], [96, 690, 22], [660, 380, 24], [330, 820, 29], [500, 812, 33],
  ] as const; // prettier-ignore
  return (
    <svg className="seachart" viewBox="0 0 760 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <path className="shoal" d="M0 640 C120 610 190 690 300 770 S520 880 760 850 V900 H0Z" />
      <path className="shoal" d="M760 0 H470 C500 70 610 110 640 210 S600 330 690 390 S740 470 760 480Z" />
      <path className="coast" d="M0 720 C90 700 160 760 240 820 S420 900 440 900 H0Z" />
      <path className="coast" d="M760 0 H560 C580 60 660 90 690 180 S660 300 730 340 L760 356Z" />
      {[180, 360, 540, 720].map((y) => (
        <path key={y} className="grid" d={`M0 ${y} H760`} />
      ))}
      {[190, 380, 570].map((x) => (
        <path key={x} className="grid" d={`M${x} 0 V900`} />
      ))}
      {soundings.map(([x, y, fathoms]) => (
        <text key={`${x} ${y}`} className="sounding" x={x} y={y}>
          {fathoms}
        </text>
      ))}
      <g className="rose" transform="translate(150 190)">
        <circle r="66" />
        <circle r="52" />
        {Array.from({ length: 36 }, (_, i) => (
          <path key={i} d={`M0 -66 V${i % 9 === 0 ? -44 : i % 3 === 0 ? -56 : -60}`} transform={`rotate(${i * 10})`} />
        ))}
        <path className="needle" d="M0 -82 L7 -44 H-7Z" />
      </g>
      <path className="route" pathLength={1} d="M214 800 C250 640 330 560 420 470 S600 330 668 232" />
      <g className="caution">
        <circle cx="560" cy="356" r="82" />
        <text x="548" y="240">Port closed, 7 days</text>
      </g>
      <path className="detour" pathLength={1} d="M420 470 C520 470 560 520 640 480 S716 396 722 352" />
      <circle className="harbour" cx="214" cy="800" r="6" />
      <circle className="harbour" cx="668" cy="232" r="6" />
      <circle className="harbour safe" cx="722" cy="352" r="6" />
      <path className="vessel" d="M0 -13 L8 11 L0 6 L-8 11Z" transform="translate(420 470) rotate(48)" />
    </svg>
  );
}
