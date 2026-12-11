import React from "react";

export function SentimentDonutChart({ positive, negative, neutral }) {
  const total = positive + negative + neutral;
  if (total === 0) {
    return <p className="card-subtitle">No sentiment data yet.</p>;
  }

  const radius = 54;
  const circumference = 2 * Math.PI * radius;

  const posLen = (positive / total) * circumference;
  const negLen = (negative / total) * circumference;
  const neuLen = (neutral / total) * circumference;

  const pct = (val) => Math.round((val / total) * 100);

  return (
    <div className="donut-wrap">
      <svg width="144" height="144" viewBox="0 0 144 144" aria-label="Overall Sentiment Distribution">
        <circle cx="72" cy="72" r={radius} fill="none" stroke="#f1f5f9" strokeWidth="18" />
        {positive > 0 && (
          <circle
            cx="72"
            cy="72"
            r={radius}
            fill="none"
            stroke="#16a34a"
            strokeWidth="18"
            strokeDasharray={`${posLen} ${circumference}`}
            strokeDashoffset="0"
            transform="rotate(-90 72 72)"
          />
        )}
        {negative > 0 && (
          <circle
            cx="72"
            cy="72"
            r={radius}
            fill="none"
            stroke="#dc2626"
            strokeWidth="18"
            strokeDasharray={`${negLen} ${circumference}`}
            strokeDashoffset={-posLen}
            transform="rotate(-90 72 72)"
          />
        )}
        {neutral > 0 && (
          <circle
            cx="72"
            cy="72"
            r={radius}
            fill="none"
            stroke="#64748b"
            strokeWidth="18"
            strokeDasharray={`${neuLen} ${circumference}`}
            strokeDashoffset={-(posLen + negLen)}
            transform="rotate(-90 72 72)"
          />
        )}
        <text x="72" y="68" textAnchor="middle" fontSize="20" fontWeight="700" fill="#0f172a">
          {total}
        </text>
        <text x="72" y="86" textAnchor="middle" fontSize="11" fill="#64748b">
          reviews
        </text>
      </svg>

      <div className="legend-list">
        <div className="legend-item">
          <span className="legend-left">
            <span className="dot" style={{ background: "#16a34a" }} />
            Positive
          </span>
          <strong>
            {positive} ({pct(positive)}%)
          </strong>
        </div>
        <div className="legend-item">
          <span className="legend-left">
            <span className="dot" style={{ background: "#dc2626" }} />
            Negative
          </span>
          <strong>
            {negative} ({pct(negative)}%)
          </strong>
        </div>
        <div className="legend-item">
          <span className="legend-left">
            <span className="dot" style={{ background: "#64748b" }} />
            Neutral
          </span>
          <strong>
            {neutral} ({pct(neutral)}%)
          </strong>
        </div>
      </div>
    </div>
  );
}

export function ThemeSentimentChart({ themes, onSelectTheme }) {
  const realThemes = themes.filter((t) => !t.is_none);
  if (realThemes.length === 0) {
    return <p className="card-subtitle">No themes discovered yet.</p>;
  }

  const maxReviews = Math.max(...realThemes.map((t) => t.total_reviews), 1);

  return (
    <div className="hbar-list">
      {realThemes.map((theme) => {
        const totalForBar =
          theme.positive_count + theme.negative_count + theme.neutral_count || 1;
        const barWidthPct = (theme.total_reviews / maxReviews) * 100;
        const posPct = (theme.positive_count / totalForBar) * 100;
        const negPct = (theme.negative_count / totalForBar) * 100;
        const neuPct = (theme.neutral_count / totalForBar) * 100;

        return (
          <div
            key={theme.id}
            className="hbar-row"
            onClick={() => onSelectTheme(theme.id)}
            title={`${theme.name}: ${theme.positive_count} positive, ${theme.negative_count} negative, ${theme.neutral_count} neutral`}
          >
            <span className="hbar-label">{theme.name}</span>
            <div className="hbar-track">
              <div style={{ width: `${barWidthPct}%`, display: "flex", height: "100%" }}>
                {posPct > 0 && <div className="hbar-seg-pos" style={{ width: `${posPct}%` }} />}
                {negPct > 0 && <div className="hbar-seg-neg" style={{ width: `${negPct}%` }} />}
                {neuPct > 0 && <div className="hbar-seg-neu" style={{ width: `${neuPct}%` }} />}
              </div>
            </div>
            <span className="hbar-total">{theme.total_reviews}</span>
          </div>
        );
      })}
    </div>
  );
}

export function MonthlyTrendsChart({ trends }) {
  if (!trends || trends.length === 0) {
    return <p className="card-subtitle">No monthly trend data available for the selected filters.</p>;
  }

  const maxTotal = Math.max(...trends.map((m) => m.total_reviews), 1);
  const maxBarPx = 135;

  // Summarize change between the last two months to show direction clearly.
  let trendNote = "";
  if (trends.length >= 2) {
    const prev = trends[trends.length - 2];
    const curr = trends[trends.length - 1];
    const prevPosPct = prev.total_reviews ? Math.round((prev.positive / prev.total_reviews) * 100) : 0;
    const currPosPct = curr.total_reviews ? Math.round((curr.positive / curr.total_reviews) * 100) : 0;
    const diff = currPosPct - prevPosPct;
    if (diff > 0) {
      trendNote = `Positive share improved by +${diff}% in ${curr.label} (${currPosPct}% vs ${prevPosPct}% in ${prev.label}).`;
    } else if (diff < 0) {
      trendNote = `Positive share declined by ${diff}% in ${curr.label} (${currPosPct}% vs ${prevPosPct}% in ${prev.label}).`;
    } else {
      trendNote = `Positive share stayed steady at ${currPosPct}% in ${curr.label}.`;
    }
  }

  return (
    <div>
      <div className="trends-bars">
        {trends.map((m) => {
          const totalPx = Math.max(4, Math.round((m.total_reviews / maxTotal) * maxBarPx));
          const posPx = Math.round((m.positive / Math.max(m.total_reviews, 1)) * totalPx);
          const negPx = Math.round((m.negative / Math.max(m.total_reviews, 1)) * totalPx);
          const neuPx = Math.max(0, totalPx - posPx - negPx);

          return (
            <div
              key={m.month}
              className="trend-col"
              title={`${m.label}: ${m.total_reviews} reviews (${m.positive} positive, ${m.negative} negative, ${m.neutral} neutral)`}
            >
              <span className="trend-count">{m.total_reviews}</span>
              <div className="trend-stack" style={{ height: `${totalPx}px` }}>
                {posPx > 0 && <div style={{ height: `${posPx}px`, background: "#16a34a" }} />}
                {negPx > 0 && <div style={{ height: `${negPx}px`, background: "#dc2626" }} />}
                {neuPx > 0 && <div style={{ height: `${neuPx}px`, background: "#64748b" }} />}
              </div>
              <span className="trend-month">{m.label}</span>
            </div>
          );
        })}
      </div>

      <div className="trend-meta">
        <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
          <span>
            <span className="dot" style={{ background: "#16a34a", marginRight: 6 }} />
            Positive
          </span>
          <span>
            <span className="dot" style={{ background: "#dc2626", marginRight: 6 }} />
            Negative
          </span>
          <span>
            <span className="dot" style={{ background: "#64748b", marginRight: 6 }} />
            Neutral
          </span>
        </div>
        {trendNote && <span>{trendNote}</span>}
      </div>
    </div>
  );
}
