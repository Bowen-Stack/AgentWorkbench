import { Link } from 'react-router-dom'

/** FE-06: catch-all 404 page. */
export function NotFound() {
  return (
    <div className="mx-auto max-w-xl px-5 py-24 text-center">
      <p className="micro text-accent-text">404 · 信号丢失</p>
      <h2 className="display mt-3 text-3xl font-extrabold">页面不存在</h2>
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
