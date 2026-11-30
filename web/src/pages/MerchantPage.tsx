import { useParams } from "react-router";
import { PageHeader } from "@/components/Layout";

/** Placeholder until the merchant page lands. `:key` is the URL-decoded merchant key. */
export function MerchantPage() {
  const { key = "" } = useParams();
  return <PageHeader title={key}>Every charge and refund from this merchant.</PageHeader>;
}
