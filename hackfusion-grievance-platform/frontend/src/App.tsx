import { CitizenPortal } from './features/citizen-portal/CitizenPortal'
import { OfficerWorkQueuePage } from './features/officer-portal/OfficerWorkQueuePage'

export function App() {
  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/'
  if (pathname.startsWith('/officer')) {
    return <OfficerWorkQueuePage />
  }
  return <CitizenPortal />
}

export default App
