import { Bookmark } from 'lucide-react'
import JobCard from '../components/JobCard'
import { EmptyState, Loading, SectionEyebrow } from '../components/common'

export default function Saved({ savedJobs, loading, onSave, savedIds }) {
  return <main className="page">
    <div className="page-heading"><div><SectionEyebrow>Your shortlist</SectionEyebrow><h1>Saved for <em>later.</em></h1></div><div className="saved-count"><strong>{savedJobs.length}</strong><span>roles saved</span></div></div>
    {loading ? <Loading label="Loading saved roles…" /> : savedJobs.length
      ? <div className="job-list saved-list">{savedJobs.map(job => <JobCard key={job.id} job={job} onSave={onSave} savedIds={savedIds} />)}</div>
      : <EmptyState icon={Bookmark} title="Your shortlist is empty." large><p>Save roles from search or ask the agent to keep one.</p></EmptyState>}
  </main>
}
