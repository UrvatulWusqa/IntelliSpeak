import illustration from '../assets/login-illustration.webp';
import Logo from './Logo';

// Mockup M1: form on the left, illustration with the quote on the right.
export default function AuthLayout({ title, subtitle, children }) {
  return (
    <div className="auth-page">
      <main className="auth-panel" id="main">
        <div className="auth-card">
          <Logo tagline />
          <h1>{title}</h1>
          {subtitle && <p className="auth-subtitle">{subtitle}</p>}
          {children}
        </div>
      </main>
      <aside className="auth-art">
        <img src={illustration} alt="“Better communication builds better opportunities.” An illustrated presenter stands in a bright office." />
      </aside>
    </div>
  );
}
