import React, { useCallback, useEffect, useState } from "react";
import { API_BASE } from "./api.js";
import {
  MonthlyTrendsChart,
  SentimentDonutChart,
  ThemeSentimentChart,
} from "./components/Charts.jsx";
import ThemeDrilldown from "./components/ThemeDrilldown.jsx";

export default function App() {
  const [health, setHealth] = useState(null);
  const [statusInfo, setStatusInfo] = useState(null);
  const [overview, setOverview] = useState(null);
  const [trends, setTrends] = useState([]);
  const [selectedTheme, setSelectedTheme] = useState(null);

  const [filters, setFilters] = useState({
    city: "",
    platform: "",
    rating: "",
    month: "",
  });

  const [selectedFile, setSelectedFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");
  const [uploadError, setUploadError] = useState("");
  const [loadingDashboard, setLoadingDashboard] = useState(true);
  const [apiError, setApiError] = useState("");

  const buildFilterQuery = useCallback((activeFilters) => {
    const params = new URLSearchParams();
    if (activeFilters.city) params.set("city", activeFilters.city);
    if (activeFilters.platform) params.set("platform", activeFilters.platform);
    if (activeFilters.rating) params.set("rating", activeFilters.rating);
    if (activeFilters.month) params.set("month", activeFilters.month);
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }, []);

  const fetchStatus = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/processing-status`);
      if (!res.ok) throw new Error(`Status check failed (${res.status})`);
      const json = await res.json();
      setStatusInfo(json);
      return json;
    } catch (err) {
      setApiError(err.message);
      return null;
    }
  }, []);

  const fetchDashboardData = useCallback(
    async (activeFilters) => {
      setLoadingDashboard(true);
      setApiError("");
      const qs = buildFilterQuery(activeFilters);
      try {
        const [themesRes, trendsRes] = await Promise.all([
          fetch(`${API_BASE}/api/themes${qs}`),
          fetch(`${API_BASE}/api/trends${qs}`),
        ]);
        if (!themesRes.ok) throw new Error(`Failed to load themes (${themesRes.status})`);
        if (!trendsRes.ok) throw new Error(`Failed to load trends (${trendsRes.status})`);

        const themesJson = await themesRes.json();
        const trendsJson = await trendsRes.json();
        setOverview(themesJson);
        setTrends(trendsJson.trends || []);
      } catch (err) {
        setApiError(err.message);
      } finally {
        setLoadingDashboard(false);
      }
    },
    [buildFilterQuery]
  );

  // Initial load: health, processing status, and dashboard data.
  useEffect(() => {
    fetch(`${API_BASE}/api/health`)
      .then((r) => r.json())
      .then(setHealth)
      .catch((err) => setApiError(`Backend unreachable: ${err.message}`));

    fetchStatus();
  }, [fetchStatus]);

  useEffect(() => {
    fetchDashboardData(filters);
  }, [filters, fetchDashboardData]);

  // Poll processing status while background classification is running.
  useEffect(() => {
    if (!statusInfo) return;
    if (statusInfo.status !== "pending" && statusInfo.status !== "running") {
      return;
    }

    const prevCompleted = statusInfo.completed_count;
    const timer = setInterval(async () => {
      const latest = await fetchStatus();
      if (
        latest &&
        (latest.status === "completed" ||
          latest.status === "failed" ||
          latest.completed_count !== prevCompleted)
      ) {
        fetchDashboardData(filters);
      }
    }, 2000);

    return () => clearInterval(timer);
  }, [statusInfo, filters, fetchStatus, fetchDashboardData]);

  const handleRetryProcessing = async () => {
    setUploadError("");
    setUploadMsg("");
    setRetrying(true);
    try {
      const res = await fetch(`${API_BASE}/api/retry-processing`, { method: "POST" });
      const json = await res.json();
      if (!res.ok) {
        throw new Error(json.error || `Retry failed (${res.status})`);
      }
      setUploadMsg(json.message || "Resumed classification for remaining reviews.");
      await fetchStatus();
    } catch (err) {
      setUploadError(err.message);
    } finally {
      setRetrying(false);
    }
  };

  const handleUpload = async (e) => {
    e.preventDefault();
    setUploadError("");
    setUploadMsg("");

    if (!selectedFile) {
      setUploadError("Please select a CSV file first.");
      return;
    }

    const formData = new FormData();
    formData.append("file", selectedFile);

    setUploading(true);
    try {
      const res = await fetch(`${API_BASE}/api/import`, {
        method: "POST",
        body: formData,
      });
      const json = await res.json();
      if (!res.ok) {
        throw new Error(json.error || `Upload failed (${res.status})`);
      }
      setUploadMsg(
        `Imported ${json.imported_count} reviews${
          json.skipped_duplicates ? ` (${json.skipped_duplicates} duplicates skipped)` : ""
        }.`
      );
      await fetchStatus();
      await fetchDashboardData(filters);
    } catch (err) {
      setUploadError(err.message);
    } finally {
      setUploading(false);
    }
  };

  const resetFilters = () => {
    setFilters({ city: "", platform: "", rating: "", month: "" });
  };

  const llmMissing =
    (health && !health.llm_configured) || (statusInfo && !statusInfo.llm_configured);

  const summary = overview?.summary || {
    total_reviews: 0,
    total_themes: 0,
    total_sub_themes: 0,
    positive_reviews: 0,
    negative_reviews: 0,
    neutral_reviews: 0,
  };
  const themes = overview?.themes || [];
  const filterOptions = overview?.filters || {
    cities: [],
    platforms: [],
    ratings: [],
    months: [],
  };

  return (
    <div className="container">
      {/* Header */}
      <header className="header">
        <div>
          <h1>Zesto – Review Insights</h1>
          <p className="header-subtitle">
            Customer review themes, sentiment breakdown, and monthly trends
          </p>
        </div>
        <div className="header-actions">
          {statusInfo?.export_ready ? (
            <a
              className="btn btn-primary"
              href={`${API_BASE}/api/export/labels.csv`}
              download="labels.csv"
            >
              Download labels.csv
            </a>
          ) : (
            <button
              className="btn"
              disabled
              title="Export becomes available once all reviews finish classification"
            >
              Download labels.csv
            </button>
          )}
        </div>
      </header>

      {/* Missing LLM Key Warning */}
      {llmMissing && (
        <div className="alert alert-warning">
          <strong>No LLM API key configured.</strong> Set <code>GEMINI_API_KEY</code> or{" "}
          <code>OPENAI_API_KEY</code> in your <code>.env</code> file and restart the backend to
          classify reviews with AI.
        </div>
      )}

      {/* General API Error */}
      {apiError && <div className="alert alert-error">{apiError}</div>}

      {/* CSV Upload & Background Processing Status */}
      <section className="card">
        <div className="upload-row">
          <form className="upload-controls" onSubmit={handleUpload}>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
            />
            <button className="btn btn-primary" type="submit" disabled={uploading}>
              {uploading ? "Uploading..." : "Upload CSV"}
            </button>
          </form>

          {statusInfo && (
            <div className="status-box">
              <span>Status:</span>
              <span className={`badge badge-${statusInfo.status}`}>{statusInfo.status}</span>
              {statusInfo.total_reviews > 0 && (
                <>
                  <span>
                    {statusInfo.completed_count}/{statusInfo.total_reviews} classified (
                    {statusInfo.progress_percent}%)
                  </span>
                  <div className="progress-track">
                    <div
                      className="progress-fill"
                      style={{ width: `${statusInfo.progress_percent}%` }}
                    />
                  </div>
                </>
              )}
              {(statusInfo.status === "failed" ||
                statusInfo.status === "paused" ||
                statusInfo.failed_count > 0) &&
                statusInfo.status !== "running" && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={handleRetryProcessing}
                    disabled={retrying}
                  >
                    {retrying ? "Retrying..." : "Retry Processing"}
                  </button>
                )}
            </div>
          )}
        </div>

        {uploadMsg && (
          <div className="alert alert-info" style={{ marginTop: 12, marginBottom: 0 }}>
            {uploadMsg}
          </div>
        )}
        {uploadError && (
          <div className="alert alert-error" style={{ marginTop: 12, marginBottom: 0 }}>
            {uploadError}
          </div>
        )}
        {statusInfo?.status === "paused" && (
          <div className="alert alert-warning" style={{ marginTop: 12, marginBottom: 0 }}>
            <strong>
              Gemini daily quota exhausted ({statusInfo.completed_count}/{statusInfo.total_reviews}{" "}
              completed, {statusInfo.pending_count} pending):
            </strong>{" "}
            {statusInfo.error_message ||
              "Completed reviews are preserved and remaining reviews are paused as pending. Click Retry Processing later once quota resets or after updating your API key/model."}
          </div>
        )}
        {statusInfo?.status === "failed" && statusInfo.error_message && (
          <div className="alert alert-error" style={{ marginTop: 12, marginBottom: 0 }}>
            <strong>Processing stopped ({statusInfo.completed_count}/{statusInfo.total_reviews} completed):</strong>{" "}
            {statusInfo.error_message}{" "}
            {statusInfo.completed_count > 0 &&
              "Completed reviews are saved—click Retry Processing to resume the remaining reviews."}
          </div>
        )}
      </section>

      {/* Drill-down or Main Dashboard */}
      {selectedTheme ? (
        <ThemeDrilldown
          themeId={selectedTheme}
          filters={filters}
          onBack={() => setSelectedTheme(null)}
        />
      ) : (
        <>
          {/* Filters */}
          {(summary.total_reviews > 0 ||
            filters.city ||
            filters.platform ||
            filters.rating ||
            filters.month) && (
            <section className="card">
              <div className="filters-bar">
                <div className="filter-group">
                  <label className="filter-label" htmlFor="city-filter">
                    City
                  </label>
                  <select
                    id="city-filter"
                    className="select-input"
                    value={filters.city}
                    onChange={(e) => setFilters({ ...filters, city: e.target.value })}
                  >
                    <option value="">All Cities</option>
                    {filterOptions.cities.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="filter-group">
                  <label className="filter-label" htmlFor="platform-filter">
                    Platform
                  </label>
                  <select
                    id="platform-filter"
                    className="select-input"
                    value={filters.platform}
                    onChange={(e) => setFilters({ ...filters, platform: e.target.value })}
                  >
                    <option value="">All Platforms</option>
                    {filterOptions.platforms.map((p) => (
                      <option key={p} value={p}>
                        {p}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="filter-group">
                  <label className="filter-label" htmlFor="rating-filter">
                    Rating
                  </label>
                  <select
                    id="rating-filter"
                    className="select-input"
                    value={filters.rating}
                    onChange={(e) => setFilters({ ...filters, rating: e.target.value })}
                  >
                    <option value="">All Ratings</option>
                    {filterOptions.ratings.map((r) => (
                      <option key={r} value={String(r)}>
                        {r} ★
                      </option>
                    ))}
                  </select>
                </div>

                <div className="filter-group">
                  <label className="filter-label" htmlFor="month-filter">
                    Month
                  </label>
                  <select
                    id="month-filter"
                    className="select-input"
                    value={filters.month}
                    onChange={(e) => setFilters({ ...filters, month: e.target.value })}
                  >
                    <option value="">All Months</option>
                    {filterOptions.months.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="filter-group" style={{ justifyContent: "flex-end", paddingTop: 18 }}>
                  <button className="btn" onClick={resetFilters}>
                    Reset Filters
                  </button>
                </div>
              </div>
            </section>
          )}

          {loadingDashboard && !overview ? (
            <div className="card loading-state">Loading dashboard insights...</div>
          ) : summary.total_reviews === 0 &&
            !filters.city &&
            !filters.platform &&
            !filters.rating &&
            !filters.month ? (
            <div className="card empty-state">
              <h2>No reviews imported yet</h2>
              <p>
                Upload a reviews CSV file above (such as <code>data/reviews.csv</code>) to
                automatically discover themes, sub-themes, sentiment, and monthly trends.
              </p>
            </div>
          ) : (
            <>
              {/* Summary Cards */}
              <section className="summary-grid">
                <div className="stat-card">
                  <div className="stat-label">Total Reviews</div>
                  <div className="stat-value">{summary.total_reviews}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Total Themes</div>
                  <div className="stat-value">{summary.total_themes}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Total Sub-themes</div>
                  <div className="stat-value">{summary.total_sub_themes}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Positive Reviews</div>
                  <div className="stat-value stat-pos">{summary.positive_reviews}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Negative Reviews</div>
                  <div className="stat-value stat-neg">{summary.negative_reviews}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Neutral Reviews</div>
                  <div className="stat-value stat-neu">{summary.neutral_reviews}</div>
                </div>
              </section>

              {/* Charts Row */}
              <section className="charts-grid">
                <div className="card" style={{ marginBottom: 0 }}>
                  <div className="card-header">
                    <h2 className="card-title">Overall Sentiment Distribution</h2>
                  </div>
                  <SentimentDonutChart
                    positive={summary.positive_reviews}
                    negative={summary.negative_reviews}
                    neutral={summary.neutral_reviews}
                  />
                </div>

                <div className="card" style={{ marginBottom: 0 }}>
                  <div className="card-header">
                    <h2 className="card-title">Sentiment Across Themes</h2>
                    <span className="card-subtitle">Click a bar to view reviews</span>
                  </div>
                  <ThemeSentimentChart themes={themes} onSelectTheme={setSelectedTheme} />
                </div>
              </section>

              {/* Additional Feature: Monthly Review Trends */}
              <section className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">Monthly Review Trends</h2>
                    <p className="card-subtitle">
                      Track monthly review volume and sentiment shift over time
                    </p>
                  </div>
                </div>
                <MonthlyTrendsChart trends={trends} />
              </section>

              {/* Theme Overview Table */}
              <section className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">Theme Overview</h2>
                    <p className="card-subtitle">
                      Click any theme to drill down into the underlying customer reviews
                    </p>
                  </div>
                </div>

                {themes.length === 0 ? (
                  <p className="card-subtitle">
                    {statusInfo?.status === "running" || statusInfo?.status === "pending"
                      ? "Classification is currently running. Themes will appear shortly..."
                      : "No classified themes match the selected filters."}
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Theme</th>
                          <th>Reviews</th>
                          <th>Positive</th>
                          <th>Negative</th>
                          <th>Neutral</th>
                          <th>Sub-themes</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        {themes.map((theme) => (
                          <tr
                            key={theme.id}
                            className="theme-row-clickable"
                            onClick={() => setSelectedTheme(theme.id)}
                          >
                            <td style={{ fontWeight: 600, whiteSpace: "nowrap" }}>
                              {theme.name}
                            </td>
                            <td style={{ fontWeight: 600 }}>{theme.total_reviews}</td>
                            <td>
                              <span className="badge badge-positive">{theme.positive_count}</span>
                            </td>
                            <td>
                              <span className="badge badge-negative">{theme.negative_count}</span>
                            </td>
                            <td>
                              <span className="badge badge-neutral">{theme.neutral_count}</span>
                            </td>
                            <td>
                              <div className="subtheme-chips">
                                {theme.sub_themes.map((sub) => (
                                  <span key={sub.name} className="chip">
                                    {sub.name} ({sub.total_reviews})
                                  </span>
                                ))}
                              </div>
                            </td>
                            <td style={{ whiteSpace: "nowrap", color: "#2563eb", fontWeight: 500 }}>
                              View →
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}
        </>
      )}
    </div>
  );
}
