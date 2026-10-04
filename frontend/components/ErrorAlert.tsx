/** Inline, role-appropriate error banner. */
export default function ErrorAlert({
  message,
  lead,
}: {
  message: string;
  lead?: string;
}) {
  return (
    <div className="errorbox" role="alert">
      {lead && <b>{lead} </b>}
      {message}
    </div>
  );
}
