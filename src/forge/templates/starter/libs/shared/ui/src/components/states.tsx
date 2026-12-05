import { useLayoutEffect, useRef, useState, type ReactNode } from "react"
import { CircleAlert, Inbox, type LucideIcon } from "lucide-react"
import { Button } from "./ui/button"
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "./ui/empty"
import { Skeleton } from "./ui/skeleton"

// The three states of a screen that loads data. Screens use these instead of their own markup.

const skeletonDelay = 200
const minimumSkeletonTime = 400

function useLoadingView(loading: boolean) {
  const started = useRef<number | null>(null)
  const [keepView, setKeepView] = useState(false)

  useLayoutEffect(() => {
    if (loading) {
      started.current = performance.now()
      setKeepView(true)
      return
    }
    if (started.current === null) return

    const elapsed = performance.now() - started.current
    if (elapsed < skeletonDelay || elapsed >= skeletonDelay + minimumSkeletonTime) {
      setKeepView(false)
      return
    }
    const timer = setTimeout(() => setKeepView(false), skeletonDelay + minimumSkeletonTime - elapsed)
    return () => clearTimeout(timer)
  }, [loading])

  return loading || keepView
}

function LoadingState({ label = "Loading", rows = 3 }: { label?: string; rows?: number }) {
  const [showRows, setShowRows] = useState(false)
  useLayoutEffect(() => {
    const timer = setTimeout(() => setShowRows(true), skeletonDelay)
    return () => clearTimeout(timer)
  }, [])

  return (
    <div role="status" aria-label={label} className="flex flex-col gap-3">
      {showRows && Array.from({ length: rows }, (_, row) => (
        <Skeleton key={row} className="h-10 w-full" />
      ))}
    </div>
  )
}

function EmptyState({
  title,
  description,
  action,
  icon: Icon = Inbox,
}: {
  title: string
  description: string
  action?: ReactNode
  icon?: LucideIcon
}) {
  return (
    <Empty>
      <EmptyHeader>
        <EmptyMedia>
          <Icon />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{description}</EmptyDescription>
      </EmptyHeader>
      {action ? <EmptyContent>{action}</EmptyContent> : null}
    </Empty>
  )
}

// `message` is the API's own message, which already says what to do next.
function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <Empty role="alert">
      <EmptyHeader>
        <EmptyMedia>
          <CircleAlert />
        </EmptyMedia>
        <EmptyTitle>Something went wrong</EmptyTitle>
        <EmptyDescription>{message}</EmptyDescription>
      </EmptyHeader>
      {onRetry ? (
        <EmptyContent>
          <Button type="button" variant="outline" onClick={onRetry}>
            Try again
          </Button>
        </EmptyContent>
      ) : null}
    </Empty>
  )
}

export { EmptyState, ErrorState, LoadingState, useLoadingView }
