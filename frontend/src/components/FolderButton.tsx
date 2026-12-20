import { Check, Copy, FolderOpen } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useApp } from '@/lib/store'
import { Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'

/**
 * Leads to the folder of some results: opens the file manager on `target`
 * when the server runs on this machine, and copies the path otherwise.
 */
export function FolderButton({ folder, target }: { folder: string; target: string }) {
  const local = useApp((s) => s.server?.switchable ?? false)
  const [copied, setCopied] = useState(false)
  const show = () =>
    api.reveal(target).catch((error: Error) => toast.error('The folder could not be shown', { description: error.message }))
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(folder)
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    } catch {
      toast.error('The path could not be copied', { description: folder })
    }
  }
  return (
    <Tip label={folder} side="top">
      {local ? (
        <Button variant="outline" size="xs" className="flex-1" onClick={() => void show()}>
          <FolderOpen /> Show in folder
        </Button>
      ) : (
        <Button variant="outline" size="xs" className="flex-1" onClick={() => void copy()}>
          {copied ? <Check className="text-ok" /> : <Copy />} {copied ? 'Copied' : 'Copy folder path'}
        </Button>
      )}
    </Tip>
  )
}
