import { statusInfo } from '../../lib/presentationStatus';

export default function PresentationStatusBadge({ status }) {
  const { label, tone } = statusInfo(status);
  return <span className={`status tone-${tone}`}>{label}</span>;
}
