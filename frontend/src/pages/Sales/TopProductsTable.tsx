import { formatCurrency, formatInteger, formatShare } from '../../lib/format'
import type { ProductSales } from '../../types/dashboards'

interface Props {
  data: ProductSales[]
  totalRevenue: number
}

export function TopProductsTable({ data, totalRevenue }: Props) {
  const max = Math.max(...data.map((row) => row.revenue), 1)
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">Top products by revenue in the selected period</caption>
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs font-semibold tracking-wide text-slate-500 uppercase">
            <th scope="col" className="w-10 py-2 pr-3">
              #
            </th>
            <th scope="col" className="py-2 pr-3">
              Product
            </th>
            <th scope="col" className="py-2 pr-3">
              Category
            </th>
            <th scope="col" className="py-2 pr-3 text-right">
              Units
            </th>
            <th scope="col" className="py-2 pr-3 text-right">
              Revenue
            </th>
            <th scope="col" className="hidden w-48 py-2 md:table-cell">
              Share of revenue
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.map((row, index) => (
            <tr key={row.product_id} className="hover:bg-slate-50">
              <td className="py-2.5 pr-3 text-slate-400 tabular-nums">{index + 1}</td>
              <td className="py-2.5 pr-3 font-medium text-slate-800">{row.product}</td>
              <td className="py-2.5 pr-3">
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                  {row.category}
                </span>
              </td>
              <td className="py-2.5 pr-3 text-right text-slate-700 tabular-nums">
                {formatInteger(row.units)}
              </td>
              <td className="py-2.5 pr-3 text-right font-medium text-slate-900 tabular-nums">
                {formatCurrency(row.revenue)}
              </td>
              <td className="hidden py-2.5 md:table-cell">
                <div className="flex items-center gap-2">
                  <div className="h-1.5 flex-1 rounded-full bg-slate-100">
                    <div
                      className="h-1.5 rounded-full bg-blue-700"
                      style={{ width: `${(row.revenue / max) * 100}%` }}
                    />
                  </div>
                  <span className="w-12 text-right text-xs text-slate-500 tabular-nums">
                    {formatShare(totalRevenue ? row.revenue / totalRevenue : 0)}
                  </span>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
