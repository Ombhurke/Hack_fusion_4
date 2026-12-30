import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { CompletionFeedback } from '../src/features/citizen-portal/CompletionFeedback'

createRoot(document.getElementById('fixture')!).render(
  createElement(CompletionFeedback, { caseId: 'case-1', accountId: 'citizen-1', locale: 'en' }),
)
