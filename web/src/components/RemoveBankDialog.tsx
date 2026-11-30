import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface Props {
  institution: string;
  onConfirm: (typedName: string) => Promise<void>;
}

export function RemoveBankDialog({ institution, onConfirm }: Props) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const inputId = "confirm-remove";

  async function confirm() {
    setBusy(true);
    try {
      await onConfirm(typed);
      setOpen(false);
    } catch {
      // The caller already reported the failure (toast); keep the dialog open to retry.
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); setTyped(""); }}>
      <DialogTrigger asChild>
        <Button variant="ghost" size="sm" className="text-seal hover:bg-seal/8 hover:text-seal">
          Remove
        </Button>
      </DialogTrigger>
      <DialogContent className="gap-5">
        <DialogHeader>
          <DialogTitle className="text-xl font-semibold tracking-tight">Remove {institution}?</DialogTitle>
          <DialogDescription className="text-[0.95rem] leading-relaxed">
            This disconnects the bank in Plaid and hides its data from Claude. It does not free a
            Plaid connection: the one it used stays spent. If the bank just stopped syncing, close
            this and use Fix connection instead.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor={inputId}>Type {institution} to confirm</Label>
          <Input id={inputId} autoComplete="off" spellCheck={false} value={typed}
                 onChange={(e) => setTyped(e.target.value)} />
        </div>
        <DialogFooter>
          <Button variant="destructive" disabled={typed !== institution || busy} onClick={confirm}>
            Remove bank
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
