// src/pages/DashboardPage.jsx
import { Suspense, useEffect, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { Navigate, useNavigate, useParams } from 'react-router-dom'
import { getOrganizationType, getUserRole, resolveCooperativeId } from '../utils/auth'
import { canAccessSection, defaultSectionFor, filterNavGroups } from '../utils/roles'
import { DASHBOARD_SECTIONS, dashboardPath } from '../constants/routes'
import { useDashboardResources } from '../hooks/useDashboardResources'
import { lazyPage, PageLoadBoundary } from '../components/lazyPage'
import { LoadError, PartialListNotice } from '../components/dashboard/DashboardNotices'
import DashboardUserMenu from '../components/dashboard/DashboardUserMenu'
import {
  MembersSkeleton,
  OverviewSkeleton,
  ScoresSkeleton,
  SettingsSkeleton,
  SidebarCoopSkeleton,
  TableSectionSkeleton,
} from '../components/dashboard/DashboardSkeleton'
import OrganizationSwitcher from '../components/dashboard/OrganizationSwitcher'
import { BarChart3, Users, CreditCard, Star, MessageSquare, Settings, Sprout, Banknote, Tractor, Phone, RefreshCw, ClipboardList, Inbox, Boxes, Store, ShoppingCart, WalletCards, Megaphone } from 'lucide-react'

const Overview = lazyPage(() => import('../components/dashboard/Overview'))
const Members = lazyPage(() => import('../components/dashboard/Members'))
const Payments = lazyPage(() => import('../components/dashboard/Payments'))
const Scores = lazyPage(() => import('../components/dashboard/Scores'))
const SMS = lazyPage(() => import('../components/dashboard/SMS'))
const Loans = lazyPage(() => import('../components/dashboard/Loans'))
const Production = lazyPage(() => import('../components/dashboard/Production'))
const FarmProduction = lazyPage(() => import('../components/dashboard/FarmProduction'))
const SettingsView = lazyPage(() => import('../components/dashboard/Settings'))
const USSD = lazyPage(() => import('../components/dashboard/USSD'))
const Activity = lazyPage(() => import('../components/dashboard/Activity'))
const Workers = lazyPage(() => import('../components/dashboard/Workers'))
const Tasks = lazyPage(() => import('../components/dashboard/Tasks'))
const Attendance = lazyPage(() => import('../components/dashboard/Attendance'))
const CooperativeAttendance = lazyPage(() => import('../components/dashboard/CooperativeAttendance'))
const Announcements = lazyPage(() => import('../components/dashboard/Announcements'))
const Payroll = lazyPage(() => import('../components/dashboard/Payroll'))
const Intake = lazyPage(() => import('../components/dashboard/Intake'))
const Aggregation = lazyPage(() => import('../components/dashboard/Aggregation'))
const Buyers = lazyPage(() => import('../components/dashboard/Buyers'))
const Sales = lazyPage(() => import('../components/dashboard/Sales'))
const Settlements = lazyPage(() => import('../components/dashboard/Settlements'))

function getNavGroups(organizationType) {
  if (organizationType === 'solo_farm') {
    return [
      {
        label: 'Operations',
        items: [
          { key: 'overview', icon: <BarChart3 size={18} />, label: 'Overview' },
          { key: 'workers', icon: <Users size={18} />, label: 'Workers' },
          { key: 'tasks', icon: <ClipboardList size={18} />, label: 'Tasks' },
          { key: 'attendance', icon: <Users size={18} />, label: 'Attendance' },
          { key: 'payroll', icon: <CreditCard size={18} />, label: 'Payroll' },
          { key: 'production', icon: <Tractor size={18} />, label: 'Production' },
        ],
      },
      {
        label: 'Communications',
        items: [
          { key: 'sms', icon: <MessageSquare size={18} />, label: 'SMS broadcasts' },
          { key: 'ussd', icon: <Phone size={18} />, label: 'USSD activity' },
        ],
      },
      {
        label: 'Governance',
        items: [
          { key: 'activity', icon: <ClipboardList size={18} />, label: 'Activity log' },
        ],
      },
    ]
  }
  // Default cooperative nav
  return [
    {
      label: 'Operations',
      items: [
        { key: 'overview', icon: <BarChart3 size={18} />, label: 'Overview' },
        { key: 'members', icon: <Users size={18} />, label: 'Members' },
        { key: 'attendance', icon: <Users size={18} />, label: 'Attendance' },
        { key: 'production', icon: <Tractor size={18} />, label: 'Production' },
        { key: 'scores', icon: <Star size={18} />, label: 'Agro-AI scores' },
      ],
    },
    {
      label: 'Finance',
      items: [
        { key: 'payments', icon: <CreditCard size={18} />, label: 'Payments' },
        { key: 'loans', icon: <Banknote size={18} />, label: 'Loans' },
      ],
    },
  {
    label: 'Commerce',
    items: [
      { key: 'intake', icon: <Inbox size={18} />, label: 'Produce intake' },
      { key: 'aggregation', icon: <Boxes size={18} />, label: 'Aggregation' },
      { key: 'buyers', icon: <Store size={18} />, label: 'Buyers' },
      { key: 'sales', icon: <ShoppingCart size={18} />, label: 'Buyer sales' },
      { key: 'settlements', icon: <WalletCards size={18} />, label: 'Settlements' },
    ],
  },
    {
      label: 'Communications',
      items: [
        { key: 'sms', icon: <MessageSquare size={18} />, label: 'SMS broadcasts' },
        { key: 'ussd', icon: <Phone size={18} />, label: 'USSD activity' },
        { key: 'announcements', icon: <Megaphone size={18} />, label: 'Announcements' },
      ],
    },
    {
      label: 'Governance',
      items: [
        { key: 'activity', icon: <ClipboardList size={18} />, label: 'Activity log' },
      ],
    },
  ]
}

const TITLES = {
  overview: 'Overview',
  members:  'Members',
  workers:  'Workers',
  tasks:    'Tasks',
  attendance: 'Attendance',
  payroll: 'Payroll',
  payments: 'Payments',
  loans:    'Loans',
  production: 'Production',
  scores:   'Agro-AI credit scores',
  sms:      'SMS broadcasts',
  ussd:     'USSD activity',
  activity: 'Administrator activity',
  intake: 'Produce intake',
  aggregation: 'Aggregation batches',
  buyers: 'Produce buyers',
  sales: 'Buyer sales',
  settlements: 'Farmer settlements',
  settings: 'Settings',
  announcements: 'Announcements',
}

function resourcesFor(needs = [], uses = []) {
  return { needs, sectionResources: [...needs, ...uses] }
}

const NO_RESOURCES = resourcesFor()

/**
 * Shared data each section uses. A section cannot be shown without what it
 * `needs`; if something it only `uses` fails, the section still opens under a
 * warning. Sections that are not listed load their own data.
 */
const COOPERATIVE_SECTION_RESOURCES = {
  overview: resourcesFor(['summary']),
  members: resourcesFor(['farmers']),
  attendance: resourcesFor(['farmers']),
  payments: resourcesFor(['transactions']),
  loans: resourcesFor(['loans']),
  production: resourcesFor(['productions'], ['farmers']),
  intake: resourcesFor(['intake'], ['aggregation', 'farmers']),
  aggregation: resourcesFor(['aggregation']),
  buyers: resourcesFor(['buyers']),
  sales: resourcesFor(['sales'], ['buyers', 'aggregation']),
  settlements: resourcesFor(['settlements'], ['sales', 'farmers']),
  scores: resourcesFor(['farmers']),
  sms: resourcesFor([], ['summary']),
  settings: resourcesFor([], ['cooperative']),
}

const SOLO_SECTION_RESOURCES = {
  overview: resourcesFor(['summary']),
  sms: resourcesFor([], ['summary']),
  settings: resourcesFor([], ['cooperative']),
}

const SECTION_SKELETONS = {
  overview: OverviewSkeleton,
  members: MembersSkeleton,
  scores: ScoresSkeleton,
  settings: SettingsSkeleton,
}

/** Lists that stop at a limit, and how to describe the part that is shown. */
const PARTIAL_LISTS = {
  farmers: ['first', 'members, by name'],
  transactions: ['latest', 'payments'],
  loans: ['latest', 'loans'],
  productions: ['latest', 'production records'],
}

function partialListText(name, { rows, total }) {
  const [which, noun] = PARTIAL_LISTS[name]
  return `Showing the ${which} ${rows.length.toLocaleString()} of ${total.toLocaleString()} ${noun}. `
    + 'Search and filters cover only these. The CSV export covers all of them.'
}

const NO_ROWS = []

export default function DashboardPage({ user, onLogout }) {
  const cooperativeId = resolveCooperativeId(user)
  // A new key on workspace change drops the old workspace's data, open forms
  // and any response still on its way.
  return (
    <DashboardWorkspace
      key={cooperativeId ?? 'none'}
      user={user}
      cooperativeId={cooperativeId}
      onLogout={onLogout}
    />
  )
}

function DashboardWorkspace({ user, cooperativeId, onLogout }) {
  const navigate = useNavigate()
  const { section: urlSection } = useParams()
  const section = urlSection && DASHBOARD_SECTIONS.includes(urlSection) ? urlSection : 'overview'
  const { resources, load, ensure, invalidate } = useDashboardResources(cooperativeId)
  // Remounts sections that load their own data when Refresh is pressed.
  const [refreshCount, setRefreshCount] = useState(0)
  const reduceMotion = useReducedMotion()

  const cooperative = resources.cooperative?.data ?? null
  const organizationType = cooperative?.organization_type || getOrganizationType(user)
  const isSoloFarm = organizationType === 'solo_farm'
  const userRole = getUserRole()
  const canOpenSection = canAccessSection(section, userRole, organizationType)

  const table = isSoloFarm ? SOLO_SECTION_RESOURCES : COOPERATIVE_SECTION_RESOURCES
  const { needs, sectionResources } = (canOpenSection && table[section]) || NO_RESOURCES

  useEffect(() => { ensure(['cooperative']) }, [ensure])
  useEffect(() => { ensure(sectionResources) }, [ensure, sectionResources])

  const isLoaded = (name) => Boolean(resources[name]?.loadedAt)
  // Not requested yet counts as loading: the request starts after this render.
  const isLoading = (name) => !isLoaded(name) && (resources[name]?.pending ?? true)
  const data = (name) => resources[name]?.data ?? NO_ROWS
  const rowsOf = (name) => resources[name]?.data?.rows ?? NO_ROWS

  const loading = sectionResources.some(isLoading)
  const refreshing = [...sectionResources, 'cooperative'].some((name) => resources[name]?.pending)
  const failed = sectionResources.filter((name) => resources[name]?.error)
  const isBlocked = !loading && needs.some((name) => !isLoaded(name))
  const partialLists = sectionResources.filter((name) => resources[name]?.data?.truncated)
  const loadedTimes = sectionResources.filter(isLoaded).map((name) => resources[name].loadedAt)
  // The oldest one, so the time is true for everything on screen.
  const lastUpdated = loadedTimes.length > 0 ? new Date(Math.min(...loadedTimes)) : null
  const cooperativeLoading = isLoading('cooperative')

  function goToSection(key) {
    navigate(dashboardPath(key))
  }

  /** Reload after a change, and refetch other lists it may affect (default: all) when next opened. */
  function reloadAfterChange(names, alsoAffected) {
    invalidate(alsoAffected)
    return load(names)
  }

  function refreshAll() {
    invalidate()
    setRefreshCount((count) => count + 1)
    load([...new Set([...sectionResources, 'cooperative'])])
  }

  // New records can change trust scores, so members are refetched when next needed.
  const reloadSection = () => reloadAfterChange(sectionResources.filter((name) => name !== 'farmers'), ['farmers'])

  const navGroups = getNavGroups(organizationType)
  // Role-based nav gating (#244): mirrors backend require_roles via utils/roles.js.
  const displayNavGroups = filterNavGroups(navGroups, userRole, organizationType)
  const NAV_ITEMS = displayNavGroups.flatMap((group) => group.items)

  if (urlSection && !DASHBOARD_SECTIONS.includes(urlSection)) {
    return <Navigate to={dashboardPath('overview')} replace />
  }
  if (isSoloFarm && section === 'members') {
    return <Navigate to={dashboardPath('workers')} replace />
  }
  if (!isSoloFarm && section === 'workers') {
    return <Navigate to={dashboardPath('members')} replace />
  }
  if (!canOpenSection) {
    return <Navigate to={dashboardPath(defaultSectionFor(userRole, organizationType))} replace />
  }

  const SectionSkeleton = SECTION_SKELETONS[section] || TableSectionSkeleton

  return (
    <div className="admin-shell">
      {/* ── Sidebar ── */}
      <div className="admin-side">
        <div className="admin-side-head">
          <div className="admin-side-brand">
            <div className="admin-side-mark">
              <Sprout size={18} aria-hidden="true" />
            </div>
            <div className="admin-side-title">AgroOS</div>
          </div>
          <div className="admin-side-sub">
            <span className="admin-side-sub-label">Cooperative</span>
            <span className="admin-side-sub-name" title={cooperative?.name}>
              {cooperativeLoading ? <SidebarCoopSkeleton /> : (cooperative?.name ?? 'My Cooperative')}
            </span>
            <OrganizationSwitcher user={user} activeCooperativeId={cooperativeId} />
          </div>
        </div>
        <label className="admin-mobile-section">
          <span>Dashboard section</span>
          <select value={section} onChange={(event) => goToSection(event.target.value)}>
            {NAV_ITEMS.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
            <option value="settings">Settings</option>
          </select>
        </label>

        <nav className="admin-nav" aria-label="Dashboard sections">
          {displayNavGroups.map((group) => (
            <div className="admin-nav-group" key={group.label}>
              <div className="admin-nav-lbl">{group.label}</div>
              {group.items.map(({ key, icon, label }) => (
                <button
                  key={key}
                  className={`admin-nav-item${section === key ? ' on' : ''}`}
                  onClick={() => goToSection(key)}
                  aria-current={section === key ? 'page' : undefined}
                >
                  {icon} {label}
                </button>
              ))}
            </div>
          ))}

          <div className="admin-nav-lbl">Account</div>
          <button
            className={`admin-nav-item${section === 'settings' ? ' on' : ''}`}
            onClick={() => goToSection('settings')}
            aria-current={section === 'settings' ? 'page' : undefined}
          >
            <Settings size={18} style={{ marginRight: 8 }} /> Settings
          </button>
        </nav>
      </div>

      {/* ── Main panel ── */}
      <div className="admin-main">
        <div className="admin-topbar">
          <div className="admin-topbar-heading">
            <h1 className="admin-page-title serif">{TITLES[section]}</h1>
            {lastUpdated && (
              <span className="admin-last-updated">
                Updated {lastUpdated.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
              </span>
            )}
          </div>
          <div className="admin-topbar-actions">
            <button
              type="button"
              className="admin-refresh"
              onClick={refreshAll}
              disabled={refreshing}
              aria-label="Refresh all dashboard data"
            >
              <RefreshCw size={15} className={refreshing ? 'spin' : ''} />
              <span>{refreshing ? 'Refreshing' : 'Refresh'}</span>
            </button>
            <DashboardUserMenu user={user} onLogout={onLogout} />
          </div>
        </div>

        <div className="admin-content">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={section}
              initial={reduceMotion ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -4 }}
              transition={{ duration: reduceMotion ? 0 : 0.18, ease: 'easeOut' }}
            >
          {!loading && failed.length > 0 && (
            <LoadError
              title={isBlocked
                ? `${TITLES[section]} could not be loaded.`
                : 'Some data could not be refreshed. Showing the latest available records.'}
              errors={failed.map((name) => resources[name].error)}
              onRetry={() => load(failed)}
            />
          )}
          {partialLists.map((name) => (
            <PartialListNotice key={name}>{partialListText(name, resources[name].data)}</PartialListNotice>
          ))}
          {!isBlocked && (
            <PageLoadBoundary>
              <Suspense fallback={<SectionSkeleton />}>
                {renderSection()}
              </Suspense>
            </PageLoadBoundary>
          )}
            </motion.div>
          </AnimatePresence>
        </div>
      </div>
    </div>
  )

  function renderSection() {
    const dataStale = failed.length > 0
    switch (section) {
      case 'overview':
        return (
          <Overview
            summary={resources.summary?.data}
            loading={loading}
            onNavigate={goToSection}
          />
        )
      case 'members':
        return (
          <Members
            farmers={rowsOf('farmers')}
            cooperativeId={cooperativeId}
            onMemberAdded={() => reloadAfterChange(['farmers'], ['transactions', 'loans', 'productions'])}
            loading={loading}
          />
        )
      case 'workers':
        return <Workers key={refreshCount} cooperativeId={cooperativeId} />
      case 'tasks':
        return <Tasks key={refreshCount} cooperativeId={cooperativeId} />
      case 'attendance':
        return isSoloFarm
          ? <Attendance key={refreshCount} cooperativeId={cooperativeId} />
          : (
            <CooperativeAttendance
              cooperativeId={cooperativeId}
              farmers={rowsOf('farmers')}
              loadingMembers={loading}
              refreshToken={refreshCount}
              onRecorded={() => invalidate(['farmers'])}
            />
          )
      case 'announcements':
        return <Announcements cooperativeId={cooperativeId} userRole={userRole} />
      case 'payroll':
        return <Payroll key={refreshCount} cooperativeId={cooperativeId} />
      case 'payments':
        return (
          <Payments
            transactions={rowsOf('transactions')}
            total={resources.transactions?.data?.total}
            stats={resources.transactions?.data?.stats}
            cooperativeId={cooperativeId}
            loading={loading}
            onRefresh={() => reloadAfterChange(['transactions'], ['loans', 'farmers'])}
            dataStale={dataStale}
          />
        )
      case 'scores':
        return (
          <Scores
            farmers={rowsOf('farmers')}
            cooperativeId={cooperativeId}
            loading={loading}
            onScoreChanged={() => invalidate(['farmers'])}
          />
        )
      case 'sms':
        return <SMS cooperativeId={cooperativeId} members={resources.summary?.data?.members} />
      case 'loans':
        return (
          <Loans
            loans={rowsOf('loans')}
            total={resources.loans?.data?.total}
            stats={resources.loans?.data?.stats}
            cooperativeId={cooperativeId}
            loading={loading}
            onRefresh={() => reloadAfterChange(['loans'], ['transactions'])}
            dataStale={dataStale}
          />
        )
      case 'production':
        return isSoloFarm
          ? <FarmProduction key={refreshCount} cooperativeId={cooperativeId} />
          : (
            <Production
              farmers={rowsOf('farmers')}
              productions={rowsOf('productions')}
              total={resources.productions?.data?.total}
              stats={resources.productions?.data?.stats}
              cooperativeId={cooperativeId}
              loading={loading}
              onRefresh={reloadSection}
            />
          )
      case 'intake':
        return (
          <Intake
            records={data('intake')}
            farmers={rowsOf('farmers')}
            batches={data('aggregation')}
            cooperativeId={cooperativeId}
            loading={loading}
            onRefresh={reloadSection}
          />
        )
      case 'aggregation':
        return <Aggregation batches={data('aggregation')} cooperativeId={cooperativeId} loading={loading} onRefresh={reloadSection} />
      case 'buyers':
        return <Buyers buyers={data('buyers')} cooperativeId={cooperativeId} loading={loading} onRefresh={reloadSection} />
      case 'sales':
        return (
          <Sales
            sales={data('sales')}
            buyers={data('buyers')}
            batches={data('aggregation')}
            cooperativeId={cooperativeId}
            loading={loading}
            onRefresh={reloadSection}
          />
        )
      case 'settlements':
        return (
          <Settlements
            settlements={data('settlements')}
            sales={data('sales')}
            farmers={rowsOf('farmers')}
            cooperativeId={cooperativeId}
            loading={loading}
            onRefresh={() => reloadAfterChange(['settlements', 'sales'], ['transactions', 'loans', 'farmers'])}
          />
        )
      case 'settings':
        return (
          <SettingsView
            cooperative={cooperative}
            cooperativeId={cooperativeId}
            loading={loading}
            // A demo reset changes every list, so nothing cached is kept.
            onRefresh={() => reloadAfterChange(['cooperative'])}
          />
        )
      case 'ussd':
        return <USSD key={refreshCount} />
      case 'activity':
        return <Activity key={refreshCount} />
      default:
        return null
    }
  }
}
