// The sign-in page's left half (slice R10): what the product does, in a few
// words and three drawings. Drawn here as SVG, so nothing is fetched from
// anywhere; the example task is the development shop's, made-up data.

/** A database drawn as a graph: tables as boxes, joins as arrows, flowing into a task. */
function GraphToTask() {
  const box = (x: number, y: number, name: string, rows: string) => (
    <g key={name}>
      <rect x={x} y={y} width="104" height="40" rx="8" className="story-box" />
      <text x={x + 52} y={y + 18} className="story-box-name">
        {name}
      </text>
      <text x={x + 52} y={y + 32} className="story-box-rows">
        {rows}
      </text>
    </g>
  );
  return (
    <svg className="story-picture" viewBox="0 0 520 230" role="img" aria-labelledby="story-graph-title">
      <title id="story-graph-title">
        Tables joined in a graph, from which a task is drawn: a question, its SQL and nine checks passed
      </title>
      <defs>
        <marker id="story-head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
          <path d="M0 0L10 5L0 10z" className="story-head" />
        </marker>
      </defs>
      <path d="M118 48 L160 92" className="story-arrow" markerEnd="url(#story-head)" />
      <path d="M118 158 L160 122" className="story-arrow" markerEnd="url(#story-head)" />
      <path d="M68 68 L68 136" className="story-arrow story-arrow-found" markerEnd="url(#story-head)" />
      <path d="M266 108 L300 108" className="story-flow" markerEnd="url(#story-head)" />
      {box(14, 26, "orders", "20,000 rows")}
      {box(14, 140, "customers", "3,000 rows")}
      {box(160, 88, "regions", "8 rows")}

      <g transform="translate(306 18)">
        <rect width="204" height="196" rx="12" className="story-card" />
        <text x="14" y="24" className="story-card-label">
          TASK
        </text>
        <text x="14" y="46" className="story-card-question">
          How many products are in
        </text>
        <text x="14" y="62" className="story-card-question">
          each department?
        </text>
        <rect x="14" y="74" width="176" height="50" rx="6" className="story-code" />
        <text x="22" y="92" className="story-code-text">
          SELECT department, COUNT(*)
        </text>
        <text x="22" y="106" className="story-code-text">
          FROM products JOIN categories
        </text>
        <text x="22" y="120" className="story-code-text">
          GROUP BY department
        </text>
        {[0, 1, 2].map((row) =>
          [0, 1, 2].map((col) => (
            <g key={`${row}-${col}`} transform={`translate(${14 + col * 18} ${140 + row * 16})`}>
              <circle r="6" cx="6" cy="6" className="story-tick-dot" />
              <path d="M3 6.2l2 2 4-4.2" className="story-tick" />
            </g>
          )),
        )}
        <text x="74" y="156" className="story-card-pass">
          Nine checks passed,
        </text>
        <text x="74" y="172" className="story-card-pass">
          decided by running
        </text>
        <text x="74" y="188" className="story-card-pass">
          queries
        </text>
      </g>
    </svg>
  );
}

function Icon({ d }: { d: string }) {
  return (
    <span className="story-icon" aria-hidden="true">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d={d} />
      </svg>
    </span>
  );
}

const POINTS: { title: string; text: string; icon: string }[] = [
  {
    title: "A graph of your database",
    text: "Tables, columns, stored values and joins, declared or found from the data, each with its evidence.",
    icon: "M8.5 6a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM20.5 8a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM11.5 18a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM8.4 6.6l7.2 1M7 8.3l1.6 7.3M16.3 10l-5.6 6.2",
  },
  {
    title: "Tasks drawn by code, worded by models",
    text: "Code chooses the tables, joins and stored values; a model writes the question and its SQL.",
    icon: "M4 6h16M4 12h10M4 18h7M17 15l2 2 4-4",
  },
  {
    title: "Accepted only by running queries",
    text: "Nine checks, ending with solvers given only the question. No model's opinion accepts a task.",
    icon: "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6zM8.5 12l2.5 2.5 4.5-5",
  },
];

export function SignInStory() {
  return (
    <aside className="story" aria-label="About Graph Task Factory">
      <div className="story-inner">
        <span className="story-eyebrow">Graph Task Factory</span>
        <h2 className="story-title">Know how well AI models query your database.</h2>
        <p className="story-lead">
          Point it at a database and get validated question-and-SQL tasks: a question in plain words, its reference
          SQL, the expected result, and the evidence of every check it passed.
        </p>
        <GraphToTask />
        <ul className="story-points">
          {POINTS.map((point) => (
            <li key={point.title}>
              <Icon d={point.icon} />
              <span>
                <strong>{point.title}</strong>
                <span>{point.text}</span>
              </span>
            </li>
          ))}
        </ul>
        <p className="story-motto">Models propose; execution decides.</p>
      </div>
    </aside>
  );
}
