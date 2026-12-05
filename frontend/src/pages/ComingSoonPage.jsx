import { Link } from 'react-router-dom';
import { Construction } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';

// Placeholder for screens that later phases and modules build. Module numbers follow the SRS.
export default function ComingSoonPage({ title, module, description, breadcrumb }) {
  usePageMeta({ title, breadcrumb });
  return (
    <section className="card empty-state coming-soon" aria-labelledby="soon-heading">
      <Construction size={32} aria-hidden="true" />
      <h1 id="soon-heading">{title}</h1>
      <p className="muted">{description || `This screen arrives with ${module}.`}</p>
      <Link to="/dashboard" className="btn btn-outline">Back to Dashboard</Link>
    </section>
  );
}
