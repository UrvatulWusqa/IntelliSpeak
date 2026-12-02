import { Navigate, Route, Routes } from 'react-router-dom';
import { isSupabaseConfigured } from './lib/supabase';
import { ProtectedRoute, PublicOnlyRoute } from './components/RouteGuards';
import AppLayout from './components/AppLayout';
import AuthPage from './pages/AuthPage';
import ForgotPasswordPage from './pages/ForgotPasswordPage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import DashboardPage from './pages/DashboardPage';
import ProfilePage from './pages/ProfilePage';
import ComingSoonPage from './pages/ComingSoonPage';
import SetupNotice from './pages/SetupNotice';

export default function App() {
  if (!isSupabaseConfigured) return <SetupNotice />;

  return (
    <Routes>
      <Route element={<PublicOnlyRoute />}>
        <Route path="/login" element={<AuthPage mode="login" />} />
        <Route path="/register" element={<AuthPage mode="register" />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      </Route>
      <Route path="/reset-password" element={<ResetPasswordPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="/practice" element={<ComingSoonPage title="AI Practice" module="Module 2 (AI-Powered Coaching and Content Development)" />} />
          <Route path="/start-recording" element={<ComingSoonPage title="Start Recording" module="Module 3 (Live Practice and Real-Time Assistance)" />} />
          <Route path="/exercises" element={<ComingSoonPage title="Exercises" module="Module 9 (Feedback and Recommendation System)" />} />
          <Route path="/upload" element={<ComingSoonPage title="Upload Recording" module="Module 10 (Video Analysis, Analytics and Historical Tracking)" />} />
          <Route path="/analysis" element={<ComingSoonPage title="Analysis & Feedback" module="Modules 4 to 9 (analysis, evaluation and feedback)" />} />
          <Route path="/analysis/:sessionId" element={<ComingSoonPage title="Analysis & Feedback" module="Modules 4 to 9 (analysis, evaluation and feedback)" />} />
          <Route path="/history" element={<ComingSoonPage title="History" module="Module 10 (Video Analysis, Analytics and Historical Tracking)" />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Routes>
  );
}
