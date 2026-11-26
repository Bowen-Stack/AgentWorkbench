import { Component, type ErrorInfo, type ReactNode } from 'react'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  error: Error | null
}

/** FE-06: global catch for render errors — shows the real message, never a blank page. */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('render error', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (error) {
      return (
        <div role="alert" className="mx-auto max-w-xl px-5 py-24 text-center">
          <p className="micro text-danger">something went wrong</p>
          <h2 className="display mt-3 text-2xl font-bold">页面渲染出错</h2>
          <p className="mt-3 break-words font-mono text-[12px] leading-6 text-ink-soft">
            {error.message}
          </p>
          <button className="btn mt-6" onClick={() => window.location.reload()}>
            重新加载 ↻
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

export default ErrorBoundary
