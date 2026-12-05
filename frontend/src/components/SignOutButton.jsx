import { useNavigate } from 'react-router-dom';
import { LogOut } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { REMINDER_SHOWN_KEY } from '../lib/constants';

export default function SignOutButton({ className = 'btn btn-outline' }) {
  const { signOut } = useAuth();
  const navigate = useNavigate();

  const handleSignOut = async () => {
    await signOut();
    window.sessionStorage.removeItem(REMINDER_SHOWN_KEY);
    navigate('/login', { replace: true });
  };

  return (
    <button type="button" className={className} onClick={handleSignOut}>
      <LogOut size={16} aria-hidden="true" /> Sign out
    </button>
  );
}
