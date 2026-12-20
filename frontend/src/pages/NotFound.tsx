import { Link } from 'react-router-dom'
import { useDocumentTitle } from '../hooks/useDocumentTitle'

/** FE-06: catch-all 404 page. */
export function NotFound() {
  useDocumentTitle('页面不存在')
  return (
    <div className="mx-auto max-w-xl px-5 py-24 text-center">
      <p className="micro text-accent-text">404 · 信号丢失</p>
      <h1 className="display mt-3 text-3xl font-extrabold">页面不存在</h1>
      <p className="mt-3 text-sm leading-6 text-ink-soft">
        这个地址没有对应的任务或页面，可能链接已失效。
      </p>
      <Link to="/" className="btn mt-6">
        ◂ 返回控制台
      </Link>
    </div>
  )
}

export default NotFound
