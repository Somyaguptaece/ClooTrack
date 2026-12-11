import React, { useEffect, useState } from "react";
import { API_BASE } from "../api.js";

export default function ThemeDrilldown({ themeId, filters, onBack }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [subThemeFilter, setSubThemeFilter] = useState("");
  const [sentimentFilter, setSentimentFilter] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");

    const params = new URLSearchParams();
    if (filters.city) params.set("city", filters.city);
    if (filters.platform) params.set("platform", filters.platform);
    if (filters.rating) params.set("rating", filters.rating);
    if (filters.month) params.set("month", filters.month);
    if (subThemeFilter) params.set("sub_theme", subThemeFilter);
    if (sentimentFilter) params.set("sentiment", sentimentFilter);

    const qs = params.toString();
    fetch(`${API_BASE}/api/themes/${encodeURIComponent(themeId)}/reviews${qs ? `?${qs}` : ""}`)
      .then((res) => {
        if (!res.ok) throw new Error(`Failed to load theme reviews (${res.status})`);
        return res.json();
      })
      .then((json) => {
        if (active) setData(json);
      })
      .catch((err) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [themeId, filters, subThemeFilter, sentimentFilter]);

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <button className="btn" onClick={onBack}>
          ← Back to Dashboard
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {loading && !data ? (
        <div className="card loading-state">Loading reviews for {themeId}...</div>
      ) : data ? (
        <>
          <div className="card">
            <div className="card-header" style={{ marginBottom: 10 }}>
              <div>
                <h2 className="card-title" style={{ fontSize: "1.25rem" }}>
                  Theme: {data.theme}
                </h2>
                <p className="card-subtitle">
                  {data.total_reviews} matching reviews ({data.positive_count} positive,{" "}
                  {data.negative_count} negative, {data.neutral_count} neutral)
                </p>
              </div>
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 14, marginTop: 12 }}>
              <div>
                <div className="filter-label" style={{ marginBottom: 6 }}>
                  Sub-theme
                </div>
                <div className="pill-bar">
                  <button
                    className={`pill-btn ${subThemeFilter === "" ? "active" : ""}`}
                    onClick={() => setSubThemeFilter("")}
                  >
                    All
                  </button>
                  {data.sub_themes.map((sub) => (
                    <button
                      key={sub.name}
                      className={`pill-btn ${subThemeFilter === sub.name ? "active" : ""}`}
                      onClick={() => setSubThemeFilter(sub.name)}
                    >
                      {sub.name} ({sub.count})
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <div className="filter-label" style={{ marginBottom: 6 }}>
                  Sentiment
                </div>
                <div className="pill-bar">
                  {["", "positive", "negative", "neutral"].map((sent) => (
                    <button
                      key={sent || "all"}
                      className={`pill-btn ${sentimentFilter === sent ? "active" : ""}`}
                      onClick={() => setSentimentFilter(sent)}
                    >
                      {sent ? sent.charAt(0).toUpperCase() + sent.slice(1) : "All"}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>

          <div className="card">
            {data.reviews.length === 0 ? (
              <p className="card-subtitle">No reviews match the selected filters.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Review ID</th>
                      <th>Review Text</th>
                      <th>Sub-theme</th>
                      <th>Sentiment</th>
                      <th>Rating</th>
                      <th>City</th>
                      <th>Platform</th>
                      <th>Date</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.reviews.map((row, idx) => (
                      <tr key={`${row.review_id}-${row.sub_theme}-${idx}`}>
                        <td style={{ whiteSpace: "nowrap", fontWeight: 600 }}>
                          {row.review_id}
                        </td>
                        <td style={{ minWidth: 260 }}>{row.review_text || "(empty)"}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{row.sub_theme}</td>
                        <td>
                          <span className={`badge badge-${row.sentiment}`}>{row.sentiment}</span>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>{row.rating} ★</td>
                        <td style={{ whiteSpace: "nowrap" }}>{row.city}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{row.platform}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{row.date}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
