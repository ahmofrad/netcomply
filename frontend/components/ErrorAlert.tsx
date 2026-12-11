/** Inline, role-appropriate error banner. Optional Retry re-runs the failed load. */
export default function ErrorAlert({
  message,
  lead,
  onRetry,
}: {
  message: string;
  lead?: string;
  onRetry?: () => void;
}) {
  return (
    <div className="errorbox" role="alert">
      {lead && <b>{lead} </b>}
      {message}
      {onRetry && (
        <button type="button" className="btn btn-secondary btn-compact error-retry" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}
