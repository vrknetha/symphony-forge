import { useState, type ReactNode } from "react"
import { Button } from "./ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "./ui/collapsible"

export function FormSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="grid min-w-0 gap-4">
      <legend className="mb-4 text-base font-medium">{title}</legend>
      {children}
    </fieldset>
  )
}

export function MoreDetails({ invalid = false, children }: { invalid?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  if (invalid && !open) setOpen(true)
  return (
    <Collapsible open={open} onOpenChange={(next) => { if (!invalid) setOpen(next) }}>
      <CollapsibleTrigger asChild>
        <Button type="button" variant="outline" aria-disabled={invalid || undefined}>More details</Button>
      </CollapsibleTrigger>
      <CollapsibleContent forceMount hidden={!open}>
        <div className="grid gap-4 pt-4">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  )
}

type FormValue = string | number | boolean
type DefaultSource = "today" | "currentUser" | "lastUsed" | { options: readonly FormValue[] }

export function likelyDefaults(
  formKey: string,
  fields: Record<string, DefaultSource>,
  userId?: string,
) {
  const today = new Date()
  const date = [
    today.getFullYear(),
    String(today.getMonth() + 1).padStart(2, "0"),
    String(today.getDate()).padStart(2, "0"),
  ].join("-")
  const defaults: Record<string, FormValue> = {}
  for (const [field, source] of Object.entries(fields)) {
    let value: unknown
    if (source === "today") value = date
    else if (source === "currentUser") value = userId
    else if (source === "lastUsed") {
      try {
        const saved = document.defaultView?.localStorage.getItem(`form:${formKey}:${field}`)
        if (typeof saved === "string") value = JSON.parse(saved)
      } catch {
        // Storage can be unavailable or contain values from an earlier form.
      }
    } else if (source.options.length === 1) value = source.options[0]
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
      defaults[field] = value
    }
  }
  return defaults
}

export function rememberLastUsed<T>(
  formKey: string,
  values: T,
  fields: readonly (keyof T & string)[],
) {
  try {
    for (const field of fields) {
      const key = `form:${formKey}:${field}`
      const value = values[field]
      if (value === undefined) document.defaultView?.localStorage.removeItem(key)
      else document.defaultView?.localStorage.setItem(key, JSON.stringify(value))
    }
  } catch {
    // A successful save still counts when the browser cannot remember defaults.
  }
}
