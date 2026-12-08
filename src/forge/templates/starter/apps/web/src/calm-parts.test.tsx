import '@testing-library/jest-dom/vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { FormSection, MoreDetails, likelyDefaults, rememberLastUsed } from '@app/shared-ui/components/form-section';
import { RecordList } from '@app/shared-ui/components/record-list';
import { LoadingState, useLoadingView } from '@app/shared-ui/components/states';
import { Button } from '@app/shared-ui/components/ui/button';

// These shared parts have no existing interaction coverage. This exercises their public UI and
// helpers without adding a test-only production seam.
afterEach(() => {
  vi.useRealTimers();
});

it('opens every record field beside a seven-column list and keeps both available', async () => {
  const records = [
    { id: 'one', title: 'Order one', ...Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`field${i + 1}`, `one-${i + 1}`])) },
    { id: 'two', title: 'Order two', ...Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`field${i + 1}`, `two-${i + 1}`])) },
  ];
  const columns = Array.from({ length: 9 }, (_, i) => ({
    label: `Column ${i + 1}`,
    value: (record: (typeof records)[number]) => record[`field${i + 1}` as keyof typeof record],
    numeric: i === 1,
  }));
  const fields = Array.from({ length: 12 }, (_, i) => ({
    label: `Field ${i + 1}`,
    value: (record: (typeof records)[number]) => record[`field${i + 1}` as keyof typeof record],
  }));

  render(
    <RecordList
      records={records}
      columns={columns}
      fields={fields}
      getKey={(record) => record.id}
      getTitle={(record) => record.title}
      empty={<p>No orders yet.</p>}
    />,
  );

  expect(screen.getAllByRole('columnheader')).toHaveLength(7);
  fireEvent.click(screen.getByRole('button', { name: 'Order one' }));
  expect(screen.getByRole('dialog')).toBeTruthy();
  expect(screen.getByText('Column 1')).toBeTruthy();
  const panel = within(screen.getByRole('dialog'));
  for (let field = 1; field <= 12; field += 1) {
    expect(panel.getByText(`Field ${field}`)).toBeTruthy();
    expect(panel.getByText(`one-${field}`)).toBeTruthy();
  }

  fireEvent.click(screen.getByRole('button', { name: 'Order two' }));
  expect(within(screen.getByRole('dialog')).getByText('two-12')).toBeTruthy();
  expect(screen.getAllByRole('columnheader')).toHaveLength(7);
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Order two' })).toHaveFocus());
});

it('fills likely values and leaves them editable', () => {
  rememberLastUsed('orders', { assigneeId: 'account-2' }, ['assigneeId']);
  const defaults = likelyDefaults(
    'orders',
    {
      dueDate: 'today',
      ownerId: 'currentUser',
      assigneeId: 'lastUsed',
      category: { options: ['only'] },
    },
    'account-1',
  );
  const date = new Date();
  const today = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;

  render(
    <FormSection title="Order details">
      {Object.entries(defaults).map(([name, value]) => (
        <label key={name}>
          {name}
          <input aria-label={name} defaultValue={String(value)} />
        </label>
      ))}
    </FormSection>,
  );

  expect(screen.getByLabelText('dueDate')).toHaveValue(today);
  expect(screen.getByLabelText('ownerId')).toHaveValue('account-1');
  expect(screen.getByLabelText('assigneeId')).toHaveValue('account-2');
  expect(screen.getByLabelText('category')).toHaveValue('only');
  fireEvent.change(screen.getByLabelText('dueDate'), { target: { value: '2027-01-02' } });
  expect(screen.getByLabelText('dueDate')).toHaveValue('2027-01-02');
});

it('shows optional details when a field is invalid', () => {
  const details = (invalid: boolean) => (
    <MoreDetails invalid={invalid}>
      <label>
        Reference
        <input />
      </label>
    </MoreDetails>
  );
  const { rerender } = render(details(false));
  const trigger = screen.getByRole('button', { name: 'More details' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('textbox', { name: 'Reference' })).toBeNull();

  rerender(details(true));
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const reference = screen.getByRole('textbox', { name: 'Reference' });
  reference.focus();
  fireEvent.change(reference, { target: { value: 'Order reference' } });

  rerender(details(false));
  expect(reference).toBeVisible();
  expect(reference).toHaveFocus();
  expect(reference).toHaveValue('Order reference');
  fireEvent.click(trigger);
  expect(reference).not.toBeVisible();
});

it('keeps a pending save button disabled with its label and spinner', () => {
  const save = vi.fn();
  render(
    <Button pending onClick={save}>
      Save order
    </Button>,
  );
  const button = screen.getByRole('button', { name: 'Save order' });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute('aria-busy', 'true');
  expect(button.textContent).toContain('Save order');
  expect(button.querySelector('svg')?.classList.contains('animate-spin')).toBe(true);
  fireEvent.click(button);
  expect(save).not.toHaveBeenCalled();
});

it('delays loading rows and keeps them visible for at least 400 milliseconds', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date', 'performance'] });

  function LoadingScreen({ loading }: { loading: boolean }) {
    if (useLoadingView(loading)) return <LoadingState label="Loading orders" />;
    return <p>Orders loaded</p>;
  }

  const { container, rerender } = render(<LoadingScreen loading />);
  expect(screen.getByRole('status', { name: 'Loading orders' })).toBeTruthy();
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(0);

  await act(() => vi.advanceTimersByTime(150));
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(0);
  await act(() => vi.advanceTimersByTime(100));
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(3);
  await act(() => vi.advanceTimersByTime(50));
  rerender(<LoadingScreen loading={false} />);
  await act(() => vi.advanceTimersByTime(250));
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(3);
  await act(() => vi.advanceTimersByTime(100));
  expect(screen.getByText('Orders loaded')).toBeTruthy();
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(0);
});

it('does not show a loading placeholder when loading ends within 200 milliseconds', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date', 'performance'] });

  function LoadingScreen({ loading }: { loading: boolean }) {
    if (useLoadingView(loading)) return <LoadingState label="Loading orders" />;
    return <p>Orders loaded</p>;
  }

  const { container, rerender } = render(<LoadingScreen loading />);
  await act(() => vi.advanceTimersByTime(100));
  rerender(<LoadingScreen loading={false} />);
  await act(() => vi.advanceTimersByTime(500));
  expect(screen.getByText('Orders loaded')).toBeTruthy();
  expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(0);
});
