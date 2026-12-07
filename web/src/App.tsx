import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { DemoBanner } from './components/DemoBanner'
import { ErrorBoundary } from './components/ErrorBoundary'
import { Home } from './pages/Home'
import { Repos } from './pages/Repos'
import { Settings } from './pages/Settings'
import { SignIn } from './pages/SignIn'
import { Workspace } from './pages/Workspace'

export default function App() {
  return (
    <BrowserRouter>
      <ErrorBoundary>
      <DemoBanner />
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/repos" element={<Repos />} />
        <Route path="/signin" element={<SignIn />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/r/:snapshotId/:tab?" element={<Workspace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      </ErrorBoundary>
    </BrowserRouter>
  )
}
