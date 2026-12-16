import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import TaskTable from './TaskTable';

const task = {
  id: 'abc', name: 'web', image: 'nginx', status: 'running', uptime: 5, cpu: 1, memory: 1, created: '2026-01-01T00:00:00Z', env: [],
};
const noop = () => {};
const show = (t) => render(<TaskTable tasks={[t]} onAction={noop} onViewLogs={noop} onOpenTerminal={noop} />);
const GUARDED = ['Terminal', 'Stop', 'Restart', 'Kill', 'Remove'];

test('protected containers offer logs only', () => {
  show({ ...task, protected: true });
  GUARDED.forEach((name) => expect(screen.getByRole('button', { name })).toBeDisabled());
  expect(screen.getByRole('button', { name: 'Logs' })).toBeEnabled();
});

test('other running containers offer every action', () => {
  show(task);
  GUARDED.forEach((name) => expect(screen.getByRole('button', { name })).toBeEnabled());
});
