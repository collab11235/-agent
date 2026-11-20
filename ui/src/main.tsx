import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { JobParseProvider } from './components/JobParseTasks'
import './index.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <JobParseProvider><App /></JobParseProvider>
  </React.StrictMode>
)
