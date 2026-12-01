import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from "recharts";

type Bin = { label: string; A: number; B?: number };
export default function DistributionChart({
  data,
  comparison,
}: {
  data: Bin[];
  comparison: boolean;
}) {
  return (
    <div className="chart" aria-hidden="true">
      <ResponsiveContainer width="100%" height={240}>
        <BarChart data={data} accessibilityLayer={false}>
          <XAxis
            dataKey="label"
            tick={{ fontSize: 10, fill: "var(--marisma-muted)" }}
          />
          <YAxis
            allowDecimals={false}
            tick={{ fill: "var(--marisma-muted)" }}
          />
          <Tooltip
            contentStyle={{
              background: "var(--marisma-card)",
              color: "var(--marisma-text)",
            }}
          />
          {comparison && <Legend />}
          <Bar
            dataKey="A"
            name={comparison ? "Cohort A" : "Observations"}
            fill="var(--marisma-primary)"
            isAnimationActive={false}
          />
          {comparison && (
            <Bar
              dataKey="B"
              name="Cohort B"
              fill="#b77928"
              isAnimationActive={false}
            />
          )}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
