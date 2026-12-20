import type { AuditEntry } from "../lib/api";
import { useApi } from "../lib/useApi";

export function Audit() {
  const { data, error } = useApi<AuditEntry[]>("/audit?limit=200");
  return (
    <>
      <h1>Audit Log</h1>
      <p className="lead">Every login, settings change and broker connection. Entries can never be edited or deleted.</p>
      {error && <p className="error">{error}</p>}
      <table>
        <thead><tr><th>Time (IST)</th><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead>
        <tbody>
          {data?.map((a, i) => (
            <tr key={i}>
              <td>{new Date(a.ts).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}</td>
              <td>{a.actor}</td><td>{a.action}</td><td>{a.entity}</td>
              <td><code>{a.details ? JSON.stringify(a.details.changed ?? a.details) : ""}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
