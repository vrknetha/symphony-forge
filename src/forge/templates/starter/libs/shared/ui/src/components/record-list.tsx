import { useRef, useState, type Key, type ReactNode } from "react"
import { Button } from "./ui/button"
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "./ui/sheet"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableNumberCell, TableNumberHead, TableRow } from "./ui/table"

type RecordField<T> = {
  label: string
  value: (record: T) => ReactNode
}

export function RecordList<T>({ records, columns, fields, getKey, getTitle, empty }: {
  records: readonly T[]
  columns: readonly (RecordField<T> & { numeric?: boolean })[]
  fields: readonly RecordField<T>[]
  getKey: (record: T) => Key
  getTitle: (record: T) => string
  empty: ReactNode
}) {
  const [selectedKey, setSelectedKey] = useState<Key | null>(null)
  const [panel, setPanel] = useState<HTMLDivElement | null>(null)
  const opener = useRef<HTMLButtonElement | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const selected = records.find((record) => getKey(record) === selectedKey)
  // ponytail: cap at seven columns, add a different list only when a task needs more.
  const visibleColumns = columns.slice(0, 7)

  return (
    <div className="flex items-start">
      <div ref={list} className="min-w-0 flex-1">
        {records.length === 0 ? empty : (
          <Table>
            <TableHeader>
              <TableRow>
                {visibleColumns.map(({ label, numeric }) => {
                  const Head = numeric ? TableNumberHead : TableHead
                  return <Head key={label} scope="col">{label}</Head>
                })}
              </TableRow>
            </TableHeader>
            <TableBody>
              {records.map((record) => {
                const key = getKey(record)
                return (
                  <TableRow
                    key={key}
                    className="cursor-pointer"
                    onClick={(event) => {
                      opener.current = event.currentTarget.querySelector("button")
                      setSelectedKey(key)
                    }}
                  >
                    {visibleColumns.map(({ label, value, numeric }, index) => {
                      const Cell = numeric ? TableNumberCell : TableCell
                      return (
                        <Cell key={label}>
                          {index === 0 ? (
                            <Button
                              type="button"
                              variant="ghost"
                              aria-label={getTitle(record)}
                              aria-haspopup="dialog"
                              aria-expanded={selectedKey === key}
                            >
                              {value(record)}
                            </Button>
                          ) : value(record)}
                        </Cell>
                      )
                    })}
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </div>
      <div ref={setPanel} className={selected === undefined ? undefined : "w-2/5 min-w-0 shrink-0"} />
      <Sheet modal={false} open={selected !== undefined} onOpenChange={(open) => { if (!open) setSelectedKey(null) }}>
        {selected !== undefined && panel && (
          <SheetContent
            container={panel}
            className="relative inset-auto h-auto w-full sm:max-w-none data-[state=open]:animate-none data-[state=closed]:animate-none"
            aria-describedby={undefined}
            onInteractOutside={(event) => {
              if (list.current?.contains(event.target as Node)) event.preventDefault()
            }}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              opener.current?.focus()
            }}
          >
            <SheetHeader className="pr-10">
              <SheetTitle className="wrap-anywhere">{getTitle(selected)}</SheetTitle>
            </SheetHeader>
            <dl className="grid gap-3 px-4 pb-4 wrap-anywhere text-sm">
              {fields.map(({ label, value }) => (
                <div key={label}>
                  <dt className="font-medium">{label}</dt>
                  <dd>{value(selected)}</dd>
                </div>
              ))}
            </dl>
          </SheetContent>
        )}
      </Sheet>
    </div>
  )
}
