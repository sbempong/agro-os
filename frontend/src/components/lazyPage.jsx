import React, { lazy } from 'react'

const RETRY_DELAY_MS = 800

/** The code for a page could not be downloaded, even after a retry. */
export class PageLoadError extends Error {
  constructor(cause) {
    super('Page code could not be loaded')
    this.name = 'PageLoadError'
    this.cause = cause
  }
}

/**
 * `React.lazy` for a page or section. Retries once, because one dropped
 * request on a weak connection should not cost the user the page.
 */
export function lazyPage(load) {
  return lazy(async () => {
    try {
      return await load()
    } catch {
      await new Promise((resolve) => { setTimeout(resolve, RETRY_DELAY_MS) })
      try {
        return await load()
      } catch (error) {
        throw new PageLoadError(error)
      }
    }
  })
}

/**
 * Shown when a page's code is missing: usually a new version was deployed and
 * replaced the file, which a reload fixes. Other errors go to the app's own
 * error boundary.
 */
export class PageLoadBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    if (!(error instanceof PageLoadError)) throw error
    return (
      <div className="info-banner" role="alert" style={{ margin: '24px auto', maxWidth: 640 }}>
        <strong>This page could not be loaded.</strong>{' '}
        AgroOS may have been updated since you opened it, or your connection dropped.
        <div style={{ marginTop: 12 }}>
          <button
            type="button"
            className="btn-lg"
            style={{ padding: '8px 16px', fontSize: 13 }}
            onClick={() => window.location.reload()}
          >
            Reload page
          </button>
        </div>
      </div>
    )
  }
}
