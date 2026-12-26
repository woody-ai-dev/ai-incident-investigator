import { useCallback, useState } from "react";
import { Link } from "react-router";
import {
  getUsage,
  type KnowledgeCheckCall,
  type UsageCall,
  type UsageDashboardData,
  type UsageSort,
  type UsageTotals,
} from "../../api/usage";
import { useReadResource } from "../history/useReadResource";
import { UsageChart } from "./UsageChart";
import { dollars, duration } from "./presentation";
import styles from "./Usage.module.css";

const number = (value: number) => value.toLocaleString("en-US");

export function UsageDashboard() {
  const [days, setDays] = useState(7);
  const [sort, setSort] = useState<UsageSort>("tokens");
  const load = useCallback((signal: AbortSignal) => getUsage(days, sort, signal), [days, sort]);
  const result = useReadResource(`${days}/${sort}`, load);
  const [snapshot, setSnapshot] = useState<{ days: number; data: UsageDashboardData } | null>(null);
  if (result.status === "success" && (result.data !== snapshot?.data || snapshot.days !== days)) {
    setSnapshot({ days, data: result.data });
  }
  const data =
    result.status === "success" ? result.data : snapshot?.days === days ? snapshot.data : null;
  const recentChecks = data?.recent_knowledge_check_calls ?? [];
  return (
    <div className={styles.page}>
      <div className={styles.heading}>
        <div>
          <h1>Usage</h1>
          <p>Model usage recorded in saved investigations.</p>
        </div>
        <div className={styles.toggle} aria-label="Usage period">
          {[7, 30].map((value) => (
            <button key={value} aria-pressed={days === value} onClick={() => setDays(value)}>
              Last {value} days
            </button>
          ))}
        </div>
      </div>
      {result.status === "loading" && data === null && (
        <p className={styles.panel} role="status">
          Loading usage…
        </p>
      )}
      {result.status === "error" && (
        <div className={styles.panel}>
          <p role="alert">{result.error.message}</p>
          <button onClick={result.retry}>Try again</button>
        </div>
      )}
      {data !== null && (
        <>
          <section className={styles.usageSection} aria-labelledby="analysis-usage">
            <h2 id="analysis-usage">Investigation analysis</h2>
            <UsageTotalsCards
              totals={data.totals}
              callDetails="Includes unsuccessful analysis attempts"
            />
          </section>
          {data.totals.calls === 0 ? (
            <section className={styles.panel}>
              <h2>No recorded analysis calls</h2>
              <p>Run an investigation with AI analysis enabled to start collecting usage.</p>
              <Link to="/">New investigation →</Link>
            </section>
          ) : (
            <>
              <UsageChart key={days} daily={data.daily} />
              <section
                className={styles.panel}
                aria-label="Largest analyses"
                aria-busy={result.status === "loading"}
              >
                <div className={styles.panelHeader}>
                  <div>
                    <h2>Largest analyses</h2>
                    <p>Find the requests behind your usage.</p>
                  </div>
                  <div className={styles.toggle} aria-label="Rank analyses by">
                    {(["tokens", "cost", "duration"] as const).map((value) => (
                      <button
                        key={value}
                        aria-pressed={sort === value}
                        onClick={() => setSort(value)}
                      >
                        {value === "duration" ? "Time" : value === "tokens" ? "Tokens" : "Cost"}
                      </button>
                    ))}
                  </div>
                </div>
                {result.status !== "success" ? (
                  <p role="status">
                    {result.status === "loading"
                      ? "Updating ranking…"
                      : "Ranking could not be updated."}
                  </p>
                ) : data.largest.length === 0 ? (
                  <p>No calls have data for this ranking.</p>
                ) : (
                  <div className={styles.tableWrap}>
                    <table className={styles.table}>
                      <caption>Top five model calls · times in UTC</caption>
                      <thead>
                        <tr>
                          <th scope="col">Investigation</th>
                          <th scope="col">Tokens</th>
                          <th scope="col">Cost</th>
                          <th scope="col">Time</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.largest.map((item) => (
                          <tr key={item.investigation_id}>
                            <UsageCallCells call={item} />
                            <td>{duration(item.duration_ms)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}
          {data.knowledge_check_totals && (
            <section className={styles.usageSection} aria-labelledby="knowledge-check-usage">
              <h2 id="knowledge-check-usage">Knowledge check generation</h2>
              {data.knowledge_check_totals.calls > 0 ? (
                <UsageTotalsCards
                  totals={data.knowledge_check_totals}
                  callDetails="Includes repeated generations that were saved"
                />
              ) : (
                <div className={styles.panel}>
                  <p className={styles.note}>No saved generations with usage in this period.</p>
                </div>
              )}
              {recentChecks.length > 0 && <RecentKnowledgeCheckCalls calls={recentChecks} />}
            </section>
          )}
          <p className={styles.note}>
            Estimates cover recorded calls. Embeddings, CLI usage, and unsuccessful check
            generations are excluded.
          </p>
        </>
      )}
    </div>
  );
}

function UsageCallCells({ call }: { call: UsageCall }) {
  return (
    <>
      <td>
        <Link to={`/investigations/${call.investigation_id}`}>{call.service} →</Link>
        <small>
          {call.environment} ·{" "}
          <time dateTime={call.started_at}>
            {new Date(call.started_at).toLocaleString("en-GB", { timeZone: "UTC" })}
          </time>
        </small>
      </td>
      <td>{call.total_tokens === null ? "Not available" : number(call.total_tokens)}</td>
      <td>{dollars(call.estimated_cost_usd)}</td>
    </>
  );
}

function RecentKnowledgeCheckCalls({ calls }: { calls: KnowledgeCheckCall[] }) {
  return (
    <div className={styles.panel}>
      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <caption>Recent generations · start times in UTC</caption>
          <thead>
            <tr>
              <th scope="col">Investigation</th>
              <th scope="col">Tokens</th>
              <th scope="col">Estimated cost</th>
            </tr>
          </thead>
          <tbody>
            {calls.map((call) => (
              <tr key={call.usage_id}>
                <UsageCallCells call={call} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function UsageTotalsCards({ totals, callDetails }: { totals: UsageTotals; callDetails: string }) {
  return (
    <div className={styles.cards}>
      <article className={styles.card}>
        <span>Estimated cost</span>
        <strong>
          {dollars(
            totals.priced_calls === 0 && totals.calls > 0 ? null : totals.estimated_cost_usd,
          )}
        </strong>
        <small>
          {totals.priced_calls} of {totals.calls} calls priced · USD
        </small>
      </article>
      <article className={styles.card}>
        <span>Tokens</span>
        <strong>
          {totals.reported_calls === 0 && totals.calls > 0
            ? "Not available"
            : number(totals.total_tokens)}
        </strong>
        <small>
          {totals.reported_calls === 0 && totals.calls > 0 ? (
            "Token counts were not returned"
          ) : (
            <>
              {number(totals.input_tokens)} input · {number(totals.output_tokens)} output
              {totals.reported_calls < totals.calls &&
                ` · ${totals.reported_calls} of ${totals.calls} calls reported`}
            </>
          )}
        </small>
      </article>
      <article className={styles.card}>
        <span>Model calls</span>
        <strong>{number(totals.calls)}</strong>
        <small>{callDetails}</small>
      </article>
    </div>
  );
}
