import { Navigate, Route, Routes, useParams } from 'react-router-dom';
import { isSupabaseConfigured } from './lib/supabase';
import { ProtectedRoute, PublicOnlyRoute } from './components/RouteGuards';
import AppLayout from './components/AppLayout';
import AuthPage from './pages/AuthPage';
import ForgotPasswordPage from './pages/ForgotPasswordPage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import DashboardPage from './pages/DashboardPage';
import ProfilePage from './pages/ProfilePage';
import ComingSoonPage from './pages/ComingSoonPage';
import PresentationsPage from './pages/PresentationsPage';
import NewPresentationPage from './pages/NewPresentationPage';
import ImportPage from './pages/ImportPage';
import OutlinePage from './pages/OutlinePage';
import EditorPage from './pages/EditorPage';
import ExercisesPage from './pages/ExercisesPage';
import UploadPage from './pages/UploadPage';
import SetupNotice from './pages/SetupNotice';

const MODULE_3 = 'Module 3 (Live Practice and Real-Time Assistance)';
const MODULE_10 = 'Module 10 (Video Analysis, Analytics and Historical Tracking)';
const REPORTS_CRUMB = { label: 'Reports', to: '/reports' };

// Module 1 links (bookmarks, older notifications) still land on the right page.
function OldReportLink() {
  const { sessionId } = useParams();
  return <Navigate to={`/reports/${sessionId}`} replace />;
}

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
          <Route path="/practice" element={<ComingSoonPage title="Start practice" module={MODULE_3} />} />
          <Route path="/presentations" element={<PresentationsPage />} />
          <Route path="/presentations/new" element={<NewPresentationPage />} />
          <Route path="/presentations/import" element={<ImportPage />} />
          <Route path="/presentations/:id/outline" element={<OutlinePage />} />
          <Route path="/presentations/:id" element={<EditorPage />} />
          <Route path="/presentations/*" element={<Navigate to="/presentations" replace />} />
          <Route path="/exercises" element={<ExercisesPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/reports" element={<ComingSoonPage title="Reports" module={MODULE_10} />} />
          <Route
            path="/reports/:sessionId"
            element={(
              <ComingSoonPage
                title="Report"
                module="Modules 4 to 9 (analysis, evaluation and feedback)"
                breadcrumb={[REPORTS_CRUMB, { label: 'Report' }]}
              />
            )}
          />

          <Route path="/start-recording" element={<Navigate to="/practice" replace />} />
          <Route path="/analysis" element={<Navigate to="/reports" replace />} />
          <Route path="/analysis/:sessionId" element={<OldReportLink />} />
          <Route path="/history" element={<Navigate to="/reports" replace />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Routes>
  );
}
