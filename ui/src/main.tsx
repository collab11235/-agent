import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { JobParseProvider } from './components/JobParseTasks'
import { InterviewTaskProvider } from './components/InterviewTasks'
import { InterviewTaskResults } from './components/InterviewTaskResults'
import './index.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <InterviewTaskProvider><JobParseProvider><App /><InterviewTaskResults /></JobParseProvider></InterviewTaskProvider>
  </React.StrictMode>
)
