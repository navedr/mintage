import { useParams } from "react-router";
import { PageHeader } from "@/components/Layout";
import { humanize } from "@/lib/format";

/** Placeholder until the category detail page lands. `:category` is a primary category code. */
export function CategoryPage() {
  const { category = "" } = useParams();
  return <PageHeader title={humanize(category)}>Spending in this category over time.</PageHeader>;
}
