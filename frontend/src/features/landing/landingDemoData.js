/**
 * Strictly isolated illustrative demo data for the public Paced landing page (M07).
 *
 * Privacy invariant:
 * - Zero imports from auth, API clients, or TanStack Query caches.
 * - Never reads or displays any real user account, task, or session data.
 */

export const HERO_DEMO_TABS = [
  { id: "timeline", label: "Timeline" },
  { id: "tasks", label: "Tasks" },
  { id: "inbox", label: "Inbox & overdue" },
];

export const DEMO_TIMELINE_TASKS = [
  {
    id: "demo-tl-1",
    time: "8:30 AM – 9:00 AM",
    duration: "30 min",
    title: "Morning planning & coffee",
    category: "Personal",
    priority: "Medium",
    effort: "Low",
    status: "completed",
  },
  {
    id: "demo-tl-2",
    time: "10:00 AM – 11:30 AM",
    duration: "1h 30m",
    title: "Draft quarterly product roadmap",
    category: "Work",
    priority: "High",
    effort: "High",
    status: "ongoing",
  },
  {
    id: "demo-tl-3",
    time: "3:30 PM – 4:15 PM",
    duration: "45 min",
    title: "Evening run along the river",
    category: "Health",
    priority: "Low",
    effort: "Medium",
    status: "pending",
  },
];

export const DEMO_TASK_GROUPS = [
  {
    category: "Health",
    items: [
      {
        id: "demo-tk-1",
        title: "Book annual dental checkup",
        schedule: "All day · Thu, Dec 10",
        priority: "Medium",
        effort: "Low",
      },
      {
        id: "demo-tk-2",
        title: "Evening run along the river",
        schedule: "3:30 PM – 4:15 PM",
        priority: "Low",
        effort: "Medium",
      },
    ],
  },
  {
    category: "Work",
    items: [
      {
        id: "demo-tk-3",
        title: "Draft quarterly product roadmap",
        schedule: "10:00 AM – 11:30 AM",
        priority: "High",
        effort: "High",
      },
      {
        id: "demo-tk-4",
        title: "Send weekly architecture notes",
        schedule: "Repeats weekly · Fri",
        priority: "Medium",
        effort: "Low",
      },
    ],
  },
];

export const DEMO_INBOX_OVERDUE = {
  overdue: [
    {
      id: "demo-ov-1",
      title: "Renew library books",
      meta: "Due yesterday",
      priority: "Low",
    },
  ],
  inbox: [
    {
      id: "demo-in-1",
      title: "Research weekend hiking trails",
      meta: "Unscheduled",
      priority: "None",
    },
    {
      id: "demo-in-2",
      title: "Organize desktop screenshots",
      meta: "Unscheduled",
      priority: "Low",
    },
  ],
};

export const STORY_STEPS = [
  {
    id: "step-1",
    index: "01 / 03",
    title: "Plan your day with clarity.",
    description:
      "See your scheduled tasks in chronological order, track what is complete, and spot free gaps between commitments.",
    previewLabel: "Tuesday, December 8 · 4 hours free",
    highlights: [
      { time: "8:30 AM", label: "Morning planning & coffee", done: true },
      {
        time: "10:00 AM",
        label: "Draft quarterly product roadmap",
        active: true,
      },
      { time: "3:30 PM", label: "Evening run along the river", done: false },
    ],
  },
  {
    id: "step-2",
    index: "02 / 03",
    title: "Create tasks as life happens.",
    description:
      "Add, edit, or reschedule tasks while keeping your existing timeline visible. No need to lose your place.",
    previewLabel: "Non-modal task editor",
    highlights: [
      {
        time: "Schedule",
        label: "Timed, all-day, or unscheduled inbox",
        active: true,
      },
      {
        time: "Repeat",
        label: "Daily, weekly, monthly, or yearly rules",
        done: false,
      },
      { time: "Reminder", label: "Anchored to task start time", done: false },
    ],
  },
  {
    id: "step-3",
    index: "03 / 03",
    title: "Keep every commitment organized.",
    description:
      "Group tasks by personal categories, filter by priority or effort, and pull unscheduled ideas onto your timeline whenever you are ready.",
    previewLabel: "Grouped by category · Uncategorized last",
    highlights: [
      { time: "Work", label: "2 pending tasks · High priority", active: true },
      {
        time: "Health",
        label: "2 pending tasks · Weekly routine",
        done: false,
      },
      {
        time: "Inbox",
        label: "2 unscheduled ideas ready to place",
        done: false,
      },
    ],
  },
];

export const FEATURE_CARDS = [
  {
    id: "recurring",
    icon: "repeat",
    title: "Recurring tasks",
    description: "Set up repeating tasks for routines you want to keep.",
  },
  {
    id: "categories",
    icon: "folder",
    title: "Personal categories",
    description: "Group your tasks by the parts of your life that matter.",
  },
  {
    id: "reminders",
    icon: "bell",
    title: "Gentle reminders",
    description: "See reminders while Paced is open so you can stay on track.",
  },
  {
    id: "progress",
    icon: "check",
    title: "Progress at a glance",
    description: "Mark tasks complete and see what still needs your attention.",
  },
];

export const FAQ_ITEMS = [
  {
    id: "what-is-paced",
    question: "What is Paced?",
    answer:
      "Paced is a personal task planner that brings your day and week timeline, categorized task list, recurring routines, and unscheduled inbox together in one calm workspace.",
  },
  {
    id: "mobile-support",
    question: "Can I use Paced on my phone?",
    answer:
      "Yes. Paced adapts cleanly across desktop, tablet, and mobile browsers with responsive navigation, compact task cards, and touch-friendly forms.",
  },
  {
    id: "categories",
    question: "Can I organize tasks by category?",
    answer:
      "Yes. Create personal categories directly inside the Tasks workspace, filter by category, and view your tasks grouped alphabetically with Uncategorized last.",
  },
  {
    id: "repeating-tasks",
    question: "How do repeating tasks work?",
    answer:
      "Set daily, weekly, monthly, or yearly recurrence rules on scheduled tasks. You can edit or delete a single occurrence, this and following occurrences, or the entire series.",
  },
  {
    id: "reminders",
    question: "How do reminders work?",
    answer:
      "Reminders are delivered while Paced is open in your browser — as in-app alerts in your active tab, or as desktop notifications in background tabs if you enable browser permission in Settings. Closed-app delivery is not supported.",
  },
];
