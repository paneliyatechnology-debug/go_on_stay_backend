import React, { useCallback, useEffect, useState } from 'react';
import {
  completeOwnerTask,
  createOwnerTask,
  deleteOwnerTask,
  fetchOwnerHotelsForTasks,
  fetchOwnerTasks,
  fetchOwnerTaskStats,
  OwnerTask,
  OwnerTaskStats,
  rejectOwnerTask,
  startOwnerTask,
  verifyOwnerTask
} from '../../services/portalApi';

const CATEGORIES = [
  'HOUSEKEEPING',
  'MAINTENANCE',
  'INSPECTION',
  'FRONT_DESK',
  'INVENTORY',
  'SAFETY',
  'GUEST_REQUEST',
  'GENERAL',
  'OTHER'
];

const PRIORITIES: Array<OwnerTask['priority']> = ['LOW', 'MEDIUM', 'HIGH', 'URGENT'];
const STATUSES: Array<OwnerTask['status']> = ['PENDING', 'IN_PROGRESS', 'COMPLETED', 'VERIFIED'];

export const HostTasksPage: React.FC = () => {
  const [tasks, setTasks] = useState<OwnerTask[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const [stats, setStats] = useState<OwnerTaskStats>({
    total_tasks: 0,
    pending_tasks: 0,
    in_progress_tasks: 0,
    completed_tasks: 0,
    verified_tasks: 0,
    overdue_tasks: 0
  });
  const [hotels, setHotels] = useState<Array<{ id: number; name: string }>>([]);

  // Filters
  const [search, setSearch] = useState('');
  const [hotelFilter, setHotelFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [overdueOnly, setOverdueOnly] = useState(false);

  // UI states
  const [loading, setLoading] = useState(true);
  const [actionLoadingId, setActionLoadingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Create form state
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [hotelId, setHotelId] = useState('');
  const [category, setCategory] = useState('HOUSEKEEPING');
  const [priority, setPriority] = useState<OwnerTask['priority']>('MEDIUM');
  const [dueDate, setDueDate] = useState('');

  const loadHotels = useCallback(async () => {
    try {
      const data = await fetchOwnerHotelsForTasks();
      const list = Array.isArray(data) ? data : data?.results || [];
      setHotels(list.map((h: any) => ({ id: h.id, name: h.name })));
    } catch {
      // Hotel dropdown stays empty safely if hotels endpoint fails
    }
  }, []);

  const loadTasksAndStats = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const [tasksRes, statsRes] = await Promise.all([
        fetchOwnerTasks({
          page,
          page_size: pageSize,
          search: search || undefined,
          hotel: hotelFilter || undefined,
          status: statusFilter || undefined,
          priority: priorityFilter || undefined,
          category: categoryFilter || undefined,
          overdue: overdueOnly ? 'true' : undefined
        }),
        fetchOwnerTaskStats(hotelFilter || undefined)
      ]);
      setTasks(Array.isArray(tasksRes?.results) ? tasksRes.results : Array.isArray(tasksRes) ? tasksRes : []);
      setTotalCount(typeof tasksRes?.count === 'number' ? tasksRes.count : 0);
      setStats(statsRes);
    } catch (err: any) {
      setError(err?.message || 'Unable to load task records.');
    } finally {
      setLoading(false);
    }
  }, [page, search, hotelFilter, statusFilter, priorityFilter, categoryFilter, overdueOnly]);

  useEffect(() => {
    loadHotels();
  }, [loadHotels]);

  useEffect(() => {
    loadTasksAndStats();
  }, [loadTasksAndStats]);

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      setError('Task title is required.');
      return;
    }
    try {
      setCreating(true);
      setError(null);
      await createOwnerTask({
        hotel: hotelId ? Number(hotelId) : null,
        title: title.trim(),
        description: description.trim(),
        category,
        priority,
        due_date: dueDate || null
      });
      setTitle('');
      setDescription('');
      setHotelId('');
      setCategory('HOUSEKEEPING');
      setPriority('MEDIUM');
      setDueDate('');
      setShowCreateModal(false);
      setPage(1);
      setSuccessMsg('Task created successfully.');
      await loadTasksAndStats();
    } catch (err: any) {
      setError(err?.message || 'Failed to create task.');
    } finally {
      setCreating(false);
    }
  };

  const runTaskAction = async (taskId: number, action: () => Promise<any>, message: string) => {
    try {
      setActionLoadingId(taskId);
      setError(null);
      await action();
      setSuccessMsg(message);
      await loadTasksAndStats();
    } catch (err: any) {
      setError(err?.message || 'Action failed.');
    } finally {
      setActionLoadingId(null);
    }
  };

  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Task Management</h1>
          <p className="text-sm text-neutral-400">
            Create, execute, complete, and verify hotel operational tasks with database persistence.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowCreateModal(true)}
          className="px-4 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-sm font-semibold transition-colors"
        >
          + Create Task
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-950/60 border border-red-800 text-red-200 text-sm">
          {error}
        </div>
      )}
      {successMsg && (
        <div className="p-3 rounded-lg bg-emerald-950/60 border border-emerald-800 text-emerald-200 text-sm">
          {successMsg}
        </div>
      )}

      {/* Database-Driven Dashboard Statistics */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: 'Total Tasks', value: stats.total_tasks },
          { label: 'Pending', value: stats.pending_tasks },
          { label: 'In Progress', value: stats.in_progress_tasks },
          { label: 'Completed', value: stats.completed_tasks },
          { label: 'Verified', value: stats.verified_tasks },
          { label: 'Overdue', value: stats.overdue_tasks }
        ].map((card) => (
          <div key={card.label} className="p-4 rounded-xl bg-neutral-950 border border-neutral-800">
            <p className="text-xs text-neutral-400 uppercase tracking-wider">{card.label}</p>
            <p className="mt-1 text-2xl font-bold text-white">{card.value}</p>
          </div>
        ))}
      </div>

      {/* Filters & Search */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 p-4 rounded-xl bg-neutral-950 border border-neutral-800">
        <input
          type="text"
          value={search}
          onChange={(e) => {
            setPage(1);
            setSearch(e.target.value);
          }}
          placeholder="Search by task title..."
          className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
        />
        <select
          value={hotelFilter}
          onChange={(e) => {
            setPage(1);
            setHotelFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
        >
          <option value="">All Hotels</option>
          {hotels.map((h) => (
            <option key={h.id} value={h.id}>{h.name}</option>
          ))}
        </select>
        <select
          value={statusFilter}
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
        >
          <option value="">All Statuses</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
        <select
          value={priorityFilter}
          onChange={(e) => {
            setPage(1);
            setPriorityFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
        >
          <option value="">All Priorities</option>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>{p}</option>
          ))}
        </select>
        <select
          value={categoryFilter}
          onChange={(e) => {
            setPage(1);
            setCategoryFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
        >
          <option value="">All Categories</option>
          {CATEGORIES.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm text-neutral-300 px-2">
          <input
            type="checkbox"
            checked={overdueOnly}
            onChange={(e) => {
              setPage(1);
              setOverdueOnly(e.target.checked);
            }}
          />
          Overdue only
        </label>
      </div>

      {/* Task List */}
      <div className="rounded-xl bg-neutral-950 border border-neutral-800 overflow-hidden">
        {loading ? (
          <div className="p-10 text-center text-neutral-400 text-sm">Loading tasks...</div>
        ) : tasks.length === 0 ? (
          <div className="p-10 text-center text-neutral-400 text-sm">
            No tasks found for your selected filters.
          </div>
        ) : (
          <div className="divide-y divide-neutral-800">
            {tasks.map((task) => (
              <div key={task.id} className="p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-semibold text-white">{task.title}</h3>
                    <span className="px-2 py-0.5 text-xs rounded bg-neutral-800 text-amber-300">{task.status}</span>
                    <span className="px-2 py-0.5 text-xs rounded bg-neutral-800 text-neutral-300">{task.priority}</span>
                    <span className="px-2 py-0.5 text-xs rounded bg-neutral-800 text-neutral-400">{task.category}</span>
                    {task.is_overdue && (
                      <span className="px-2 py-0.5 text-xs rounded bg-red-900/60 text-red-300">OVERDUE</span>
                    )}
                  </div>
                  {task.description && <p className="text-sm text-neutral-400">{task.description}</p>}
                  <p className="text-xs text-neutral-500">
                    {task.hotel_name ? `Hotel: ${task.hotel_name} · ` : ''}
                    {task.due_date ? `Due: ${new Date(task.due_date).toLocaleString()}` : 'No due date'}
                  </p>
                </div>

                {/* Workflow Action Controls */}
                <div className="flex flex-wrap items-center gap-2">
                  {task.status === 'PENDING' && (
                    <button
                      type="button"
                      disabled={actionLoadingId === task.id}
                      onClick={() => runTaskAction(task.id, () => startOwnerTask(task.id), 'Task started.')}
                      className="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-xs font-semibold text-white"
                    >
                      Start Task
                    </button>
                  )}
                  {task.status === 'IN_PROGRESS' && (
                    <button
                      type="button"
                      disabled={actionLoadingId === task.id}
                      onClick={() => runTaskAction(task.id, () => completeOwnerTask(task.id), 'Task marked completed.')}
                      className="px-3 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-xs font-semibold text-white"
                    >
                      Mark Completed
                    </button>
                  )}
                  {task.status === 'COMPLETED' && (
                    <>
                      <button
                        type="button"
                        disabled={actionLoadingId === task.id}
                        onClick={() => runTaskAction(task.id, () => verifyOwnerTask(task.id), 'Task verified.')}
                        className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                      >
                        Verify Task
                      </button>
                      <button
                        type="button"
                        disabled={actionLoadingId === task.id}
                        onClick={() => runTaskAction(task.id, () => rejectOwnerTask(task.id, 'Returned for rework'), 'Task returned to In Progress.')}
                        className="px-3 py-1.5 rounded bg-orange-600 hover:bg-orange-500 text-xs font-semibold text-white"
                      >
                        Reject Verification
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    disabled={actionLoadingId === task.id}
                    onClick={() => runTaskAction(task.id, () => deleteOwnerTask(task.id), 'Task deleted.')}
                    className="px-3 py-1.5 rounded bg-neutral-800 hover:bg-red-700 text-xs font-semibold text-neutral-300 hover:text-white"
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Pagination */}
      <div className="flex items-center justify-between text-sm text-neutral-400">
        <span>Showing page {page} of {totalPages} ({totalCount} total tasks)</span>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            className="px-3 py-1.5 rounded bg-neutral-900 border border-neutral-800 disabled:opacity-40"
          >
            Previous
          </button>
          <button
            type="button"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => p + 1)}
            className="px-3 py-1.5 rounded bg-neutral-900 border border-neutral-800 disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </div>

      {/* Create Task Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <form onSubmit={handleCreateSubmit} className="w-full max-w-lg rounded-xl bg-neutral-950 border border-neutral-800 p-6 space-y-4">
            <h2 className="text-lg font-bold text-white">Create Hotel Owner Task</h2>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Task title"
              className="w-full px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
            />
            <textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Task description"
              className="w-full px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
            />
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <select
                value={hotelId}
                onChange={(e) => setHotelId(e.target.value)}
                className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
              >
                <option value="">Select hotel (optional)</option>
                {hotels.map((h) => (
                  <option key={h.id} value={h.id}>{h.name}</option>
                ))}
              </select>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value as OwnerTask['priority'])}
                className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
              >
                {PRIORITIES.map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
              <input
                type="date"
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
                className="px-3 py-2 rounded-lg bg-neutral-900 border border-neutral-700 text-sm text-white"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCreateModal(false)}
                className="px-4 py-2 rounded-lg bg-neutral-800 text-sm text-neutral-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={creating}
                className="px-4 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-sm font-semibold text-white"
              >
                {creating ? 'Creating...' : 'Create Task'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
