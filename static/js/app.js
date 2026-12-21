/**
 * SHANZA (TStore) Admin Dashboard - Alpine.js Application Controller
 */
function shanzaApp() {
  const I18N = window.SHANZA_I18N;

  return {
    // Core UI & Auth State
    lang: localStorage.getItem('shanza_lang') || 'ar',
    darkMode: localStorage.getItem('shanza_dark') === 'true',
    sidebarOpen: false,
    sidebarGroups: (() => {
      try {
        const saved = JSON.parse(localStorage.getItem('shanza_sidebar_groups') || 'null');
        if (saved && typeof saved === 'object') {
          return {
            orders: Boolean(saved.orders),
            products: Boolean(saved.products),
            finance: Boolean(saved.finance),
            drivers: Boolean(saved.drivers),
            marketing: Boolean(saved.marketing),
            crm: Boolean(saved.crm),
          };
        }
      } catch (_) {}
      return { orders: true, products: false, finance: false, drivers: false, marketing: false, crm: false };
    })(),
    activeTab: 'overview',
    loadingAuth: true,
    user: null,
    loginForm: { email: '', password: '' },
    showPassword: false,
    loginLoading: false,
    loginError: '',
    dbModeBanner: null,

    // Toast & Confirmation Dialog (Apple HIG)
    toast: { visible: false, message: '', type: 'success' },
    confirmModal: { open: false, title: '', message: '', confirmLabel: '', isDestructive: true, onConfirm: null },
    _toastTimer: null,
    _supportPollTimer: null,

    // Charts
    _revChart: null,
    _statusChart: null,
    _govChart: null,
    _reportTrendChart: null,

    // Interactive Delivery & Picker Maps (Leaflet + Esri World Street / Satellite / Topo — Zero API Key)
    _orderMap: null,
    _orderMapTile: null,
    _orderMapMarker: null,
    _orderMapAccuracy: null,
    _orderMapLayer: 'street',
    _orderMapCenter: [15.3694, 44.1910],
    _orderMapZoom: 13,
    _manualMap: null,
    _manualMapTile: null,
    _manualMapMarker: null,
    _manualMapLayer: 'street',
    manualMapSearch: '',
    manualMapSearchResults: [],

    // Data Stores
    dashboardDays: 30,
    dashboardData: { kpis: {}, charts: {}, top_products: [], low_stock_products: [], recent_orders: [], badges: {} },

    // Executive Comprehensive Reports State
    reportFilter: {
      days: 30,
      from_date: '',
      to_date: '',
      category_id: '',
      product_id: '',
      supplier_id: '',
      customer_id: '',
      order_status: '',
      order_query: '',
      q: '',
    },
    reportSearchSuggestions: {
      categories: [],
      products: [],
      suppliers: [],
      customers: [],
      recent_orders: [],
    },
    reportSearchOpen: false,
    reportSearchLoading: false,
    _reportSearchTimer: null,
    reportFilterOptions: {
      categories: [],
      products: [],
      suppliers: [],
      customers: [],
      recent_orders: [],
      order_statuses: ['pending', 'confirmed', 'processing', 'shipped', 'delivered', 'cancelled', 'refunded'],
    },
    _reportFiltersLoaded: false,
    reportLoading: false,
    comprehensiveReport: null,
    reportShowSuppliers: localStorage.getItem('shanza_report_show_suppliers') !== 'false',
    invoiceShowSuppliers: localStorage.getItem('shanza_invoice_show_suppliers') !== 'false',
    // Finance & Double-Entry Accounting State
    financeFilter: { days: 30, from_date: '', to_date: '' },
    financeLoading: false,
    financeSubTab: 'overview',
    financeOverview: null,
    financeAccounts: [],
    financeTrialBalance: { total_debit: 0, total_credit: 0, difference: 0, is_balanced: true },
    financeJournal: [],
    financeExpenses: [],
    financeSupplierPayouts: [],
    showExpenseModal: false,
    savingExpense: false,
    expenseForm: { title: '', category: 'operations', amount: '', payment_method: 'cash', expense_date: '', reference_no: '', notes: '' },
    showSupplierPayoutModal: false,
    savingSupplierPayout: false,
    supplierPayoutForm: { supplier_id: '', supplier_name: '', max_remaining: 0, amount: '', payment_method: 'cash', payment_reference: '', payout_date: '', notes: '' },
    showJournalModal: false,
    savingJournal: false,
    journalForm: {
      description: '',
      entry_date: '',
      lines: [
        { account_code: '5100', debit: '', credit: '', memo: '' },
        { account_code: '1010', debit: '', credit: '', memo: '' },
      ],
    },
    reportVisible: {
      filtered_detail: true,
      executive: true,
      orders: true,
      payments: true,
      shipping: true,
      drivers: true,
      catalog: true,
      inventory: true,
      marketing: true,
      customers: true,
      governance: true,
    },

    orders: [],
    ordersPagination: { page: 1, page_size: 20, total: 0, total_pages: 1 },
    ordersFilter: { search: '', status: '', payment_status: '', payment_method: '', governorate: '', source: '' },
    selectedOrderDetail: null,
    showOrderDrawer: false,
    showInvoiceModal: false,
    showProductDetailViewModal: false,
    activeProductDetail: null,
    statusTransitionForm: { status: '', note: '' },
    deliveryForm: { assigned_driver_name: '', assigned_driver_phone: '', tracking_number: '', admin_notes: '' },
    showManualOrderModal: false,
    manualOrderForm: {
      customer_name: '', customer_phone: '', governorate: 'صنعاء', district: '', address_line1: '', address_line2: '',
      latitude: null, longitude: null,
      payment_method: 'cash', payment_reference: '', coupon_code: '', source: 'whatsapp', notes: '',
      items: [{ product_id: '', product_name: '', price: 0, quantity: 1 }],
    },

    transfers: [],
    transfersFilter: { search: '', driver_id: '', payment_status: 'needs_action', payment_method: '' },
    paymentAccounts: [],
    checkoutPaymentPolicy: { min_order_amount: 1000, cod_max_enabled: true, cod_max_amount: 5000 },
    savingCheckoutPaymentPolicy: false,
    showPaymentAccountModal: false,
    showPaymentAccountUrlInput: false,
    paymentAccountForm: {},
    verifyModal: { open: false, order: null, payment_status: 'paid', note: '' },

    products: [],
    productsPagination: { page: 1, page_size: 20, total: 0, total_pages: 1 },
    productsFilter: { search: '', category_id: '', brand_id: '', supplier_id: '', stock_status: 'all', is_yemeni: '' },
    showProductModal: false,
    showImageUrlInput: false,
    customImageUrl: '',
    productForm: {},
    productFormError: '',
    savingProduct: false,
    productAttrRows: [],
    productColors: [],
    customColorName: '',
    customColorHex: '#722F37',
    colorPresets: [
      { name: 'أسود', en: 'Black', hex: '#111827' },
      { name: 'أبيض', en: 'White', hex: '#FFFFFF' },
      { name: 'عنابي', en: 'Burgundy', hex: '#722F37' },
      { name: 'أحمر', en: 'Red', hex: '#DC2626' },
      { name: 'أزرق', en: 'Blue', hex: '#2563EB' },
      { name: 'سماوي', en: 'Sky Blue', hex: '#38BDF8' },
      { name: 'كحلي', en: 'Navy', hex: '#1E3A8A' },
      { name: 'تركواز', en: 'Turquoise', hex: '#14B8A6' },
      { name: 'أخضر', en: 'Green', hex: '#16A34A' },
      { name: 'زيتوني', en: 'Olive', hex: '#556B2F' },
      { name: 'أصفر', en: 'Yellow', hex: '#FACC15' },
      { name: 'برتقالي', en: 'Orange', hex: '#F97316' },
      { name: 'وردي', en: 'Pink', hex: '#EC4899' },
      { name: 'بنفسجي', en: 'Purple', hex: '#8B5CF6' },
      { name: 'بني', en: 'Brown', hex: '#654321' },
      { name: 'بيج', en: 'Beige', hex: '#D6C2A5' },
      { name: 'كريمي', en: 'Cream', hex: '#FAF5E8' },
      { name: 'ذهبي', en: 'Gold', hex: '#D4AF37' },
      { name: 'فضي', en: 'Silver', hex: '#CBD5E1' },
      { name: 'تيتانيوم', en: 'Titanium', hex: '#878681' },
      { name: 'رمادي', en: 'Grey', hex: '#6B7280' },
    ],
    productVariations: [],
    variationForm: { sku: '', price: 0, sale_price: null, stock: 0, image_url: '', color: '', size: '', attrText: '' },

    movements: [],
    movementsPagination: { page: 1, page_size: 25, total: 0, total_pages: 1 },
    adjustForm: { product_id: '', variation_id: '', change_qty: 10, reason: 'restock', notes: '' },

    categories: [],
    categoryTree: [],
    brands: [],
    brandsSearch: '',
    brandsFilterCategoryId: '',
    brandCategorySearch: '',
    showCategoryModal: false,
    showCategoryUrlInput: false,
    categoryForm: {},
    showBrandModal: false,
    showBrandUrlInput: false,
    brandForm: {},

    suppliers: [],
    suppliersSearch: '',
    showSupplierModal: false,
    supplierModalFromProduct: false,
    supplierForm: {},
    supplierFormError: '',
    savingSupplier: false,

    supplierItemsSearch: '',
    supplierItemFilter: '',
    selectedSupplierForItemsId: '',
    selectedSupplierForItems: null,
    supplierItemsProducts: [],
    loadingSupplierItems: false,

    shippingZones: [],
    allActiveShippingZones: [],
    zonesSearch: '',
    showZoneModal: false,
    zoneForm: {},
    deliverySplitPolicy: { driver_share_percent: 80, platform_share_percent: 20 },
    savingDeliverySplit: false,

    drivers: [],
    driversSummary: {},
    driversSearch: '',
    driversGovernorateFilter: '',
    driversFromDate: '',
    driversToDate: '',
    // Live Fleet Tracking State
    trackingDrivers: [],
    trackingSummary: {},
    trackingLoading: false,
    trackingSearch: '',
    trackingStateFilter: 'all',
    trackingGovernorate: '',
    trackingRefreshSec: 10,
    trackingLastUpdated: '',
    trackingMapLayer: 'street',
    trackingShowDestinations: true,
    trackingShowTrail: true,
    trackingFullscreen: false,
    selectedTrackedDriverId: '',
    trackingTrailHours: 12,
    trackingTrailPoints: [],
    trackingTrailStops: [],
    trackingTrailStats: {},
    trackingTrailLoading: false,
    trackingReplayPlaying: false,
    trackingReplayIndex: 0,
    _trackingPollTimer: null,
    _trackingReplayTimer: null,
    _trackingMap: null,
    _trackingMapTile: null,
    _trackingDriverMarkers: null,
    _trackingDestLayer: null,
    _trackingTrailLayer: null,
    _trackingReplayMarker: null,
    _trackingDidInitialFit: false,
    cashboxStatusFilter: 'all',
    selectedCashboxDriverId: '',
    cashboxDriverLookupQuery: '',
    cashboxDriverDropdownOpen: false,
    driverSettlementsHistory: [],
    showDriverModal: false,
    driverForm: {},
    driverFormError: '',
    savingDriver: false,
    showDriverAccountModal: false,
    driverAccountForm: {},
    driverAccountError: '',
    savingDriverAccount: false,
    driverAccountShowPassword: false,
    showDriverBlockModal: false,
    driverBlockForm: {},
    driverBlockError: '',
    savingDriverBlock: false,
    showDriverReportModal: false,
    driverReportLoading: false,
    activeDriverReport: null,
    driverReportFromDate: '',
    driverReportToDate: '',
    driverReportSettlementStatus: 'all',
    showSettlementModal: false,
    settlementForm: {},
    savingSettlement: false,
    paymentsDriversSearch: '',
    showCashboxTxModal: false,
    cashboxTxForm: {},
    savingCashboxTx: false,

    banners: [],
    showBannerModal: false,
    showBannerUrlInput: false,
    bannerForm: {},
    bannerModalError: '',
    bannerSaving: false,
    localPreviewUrls: {},
    pendingProductUploads: [],
    uploadState: { active: false, slot: '', bucket: '', percent: 0, message: '', error: '', fileName: '' },

    coupons: [],
    showCouponModal: false,
    couponForm: {},
    couponUsagesModal: { open: false, code: '', items: [] },

    flashSales: [],
    showFlashSaleModal: false,
    flashSaleForm: {},
    flashSaleItemModal: { open: false, sale_id: '', product_id: '', flash_price: 0, stock_limit: 20, sort_order: 1 },

    customers: [],
    customersPagination: { page: 1, page_size: 20, total: 0, total_pages: 1 },
    customersFilter: { search: '', is_blocked: '' },
    customerDetail: null,
    showCustomerModal: false,
    blockModal: { open: false, customer: null, is_blocked: true, blocked_reason: '' },

    reviews: [],
    reviewsPagination: { page: 1, page_size: 20, total: 0, total_pages: 1 },
    reviewsFilter: { rating: '', is_hidden: '', has_reply: '', search: '' },
    reviewReplyModal: { open: false, review: null, admin_reply: '' },

    conversations: [],
    convFilter: { status: '', priority: '', search: '', assigned_to_me: false },
    activeConv: null,
    activeMessages: [],
    cannedReplies: [],
    chatReplyText: '',

    campaigns: [],
    campaignForm: { title: '', body: '', type: 'promotion', target_audience: 'all', target_value: '' },

    inAppMessages: [],
    inAppSummary: { total: 0, active: 0, draft: 0, paused: 0, total_impressions: 0, total_clicks: 0, avg_ctr: 0 },
    inAppFilter: { status: '', layout: '' },
    inAppComposerOpen: false,
    inAppPreviewMode: 'both',
    inAppShowUrlInputs: { portrait: false, landscape: false },
    inAppDeviceTestModal: { open: false, data: null },
    inAppForm: {
      id: null,
      campaign_name: '',
      description: '',
      layout: 'card',
      bg_color: '#FFFFFF',
      text_color: '#1E1915',
      title: '',
      body: '',
      portrait_image_url: '',
      landscape_image_url: '',
      same_landscape_image: true,
      primary_button_text: 'تسوق الآن',
      primary_button_text_color: '#654321',
      primary_button_action: '',
      secondary_button_text: 'إغلاق',
      secondary_button_text_color: '#77716A',
      secondary_button_action: '',
      target_audience: 'all',
      target_value: '',
      trigger_event: 'on_app_open',
      frequency_limit: 'once_per_device',
      status: 'active',
      starts_at: '',
      ends_at: '',
    },

    settingsSubTab: 'staff',
    staffList: [],
    permissionsCatalog: [],
    rolePermissionDefaults: {},
    totalPermissionsCount: 37,
    showStaffModal: false,
    savingStaff: false,
    staffFormError: '',
    staffPermSearch: '',
    staffForm: {
      id: null,
      full_name: '',
      email: '',
      phone: '',
      password: '',
      new_password: '',
      role: 'order_operator',
      is_blocked: false,
      blocked_reason: '',
      permissions: [],
    },
    staffCreateForm: { email: '', password: '', full_name: '', phone: '', role: 'order_operator' },
    staffEditModal: { open: false, staff: null, role: '', is_blocked: false, blocked_reason: '' },
    storeSettings: [],
    otpForm: {
      whatsapp_gateway_url: '',
      whatsapp_gateway_token: '',
      clear_token: false,
      default_country_code: '967',
      test_phone: '967733271647',
    },
    otpStatus: null,
    otpBusy: false,
    otpTestResult: null,
    auditLogs: [],
    auditPagination: { page: 1, page_size: 30, total: 0, total_pages: 1 },
    auditFilter: { entity_type: '', action: '' },
    transfersPagination: { page: 1, page_size: 20, total: 0, total_pages: 1 },
    customerResetCode: null,
    allProductsPicker: [],
    systemStatus: null,
    systemActionBusy: false,
    liveMonitor: null,
    monitorLoading: false,
    monitorAutoRefresh: true,
    monitorLastUpdated: '',
    monitorTrafficFilter: 'all',
    vacuumBusy: false,
    _monitorPollTimer: null,
    r2Status: null,
    r2Busy: false,
    r2Form: {
      provider: 'cloudinary',
      enabled: true,
      cloudinary_url: '',
      cloudinary_cloud_name: '',
      cloudinary_api_key: '',
      cloudinary_api_secret: '',
      r2_account_id: '',
      s3_endpoint_url: '',
      s3_bucket: 'shanza-media',
      s3_access_key_id: '',
      s3_secret_access_key: '',
      s3_public_base_url: '',
      s3_region: 'auto',
      clear_secret: false,
    },
    r2Migrate: {
      running: false,
      totalStart: 0,
      migrated: 0,
      failed: 0,
      reclaimedMb: 0,
      remaining: 0,
      errors: [],
    },
    showProfileModal: false,
    profileForm: { full_name: '', phone: '', avatar_url: '' },
    passwordForm: { current_password: '', new_password: '' },

    // ==================== LIFECYCLE ====================
    async init() {
      this.applyThemeAndDir();
      if (!this._unhandledBound) {
        this._unhandledBound = true;
        window.addEventListener('unhandledrejection', (event) => {
          const msg = event?.reason?.message || (typeof event?.reason === 'string' ? event.reason : '');
          if (msg) this.showToast(msg, 'error');
        });
        window.addEventListener('keydown', (event) => {
          if (event.key === 'Escape') {
            if (this.showSupplierModal) {
              this.showSupplierModal = false;
              return;
            }
            this.showCustomerModal = false;
            this.showProductModal = false;
            this.showProductDetailViewModal = false;
            this.showOrderDetailModal = false;
            this.showInvoiceModal = false;
            this.showManualOrderModal = false;
            this.showStaffModal = false;
            this.showProfileModal = false;
            this.showFlashSaleModal = false;
            this.showCouponModal = false;
            this.showBannerModal = false;
          }
        });
      }
      await this.checkHealthAndSession();
    },

    escapeHtml(raw) {
      return String(raw ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    },

    storeSettingValue(key) {
      const hit = (this.storeSettings || []).find((s) => s.key === key);
      return hit ? hit.value : null;
    },

    storeWebsiteHost() {
      const raw = String(this.storeSettingValue('store_identity')?.website || 'shanza.ye');
      return raw.replace(/^https?:\/\//i, '');
    },

    orderBarcodeBars(orderNumber) {
      const text = String(orderNumber || 'SHANZA').toUpperCase();
      const bars = [];
      let x = 8;
      // Start guard
      bars.push({ x, w: 2 }); x += 4;
      bars.push({ x, w: 1 }); x += 3;
      for (let i = 0; i < text.length && x < 164; i++) {
        const code = text.charCodeAt(i);
        const w1 = (code % 3) + 1;
        const g1 = ((code >> 2) % 2) + 1;
        const w2 = ((code >> 3) % 3) + 1;
        const g2 = ((code >> 5) % 2) + 1;
        bars.push({ x, w: w1 }); x += w1 + g1;
        if (x < 164) {
          bars.push({ x, w: w2 }); x += w2 + g2;
        }
      }
      // End guard
      bars.push({ x: Math.min(x, 166), w: 2 });
      return bars;
    },

    async ensureAllProductsPicker() {
      if (this.allProductsPicker.length > 0) return;
      try {
        const res = await this.api('/api/products?page=1&page_size=200');
        this.allProductsPicker = res.data || [];
      } catch (_) {
        this.allProductsPicker = this.products || [];
      }
    },

    applyThemeAndDir() {
      document.documentElement.lang = this.lang;
      document.documentElement.dir = this.lang === 'ar' ? 'rtl' : 'ltr';
      document.documentElement.classList.toggle('dark', this.darkMode);
    },

    toggleLang() {
      this.lang = this.lang === 'ar' ? 'en' : 'ar';
      localStorage.setItem('shanza_lang', this.lang);
      this.applyThemeAndDir();
      if (this.activeTab === 'overview') {
        this.$nextTick(() => this.renderCharts());
      } else if (this.activeTab === 'reports') {
        this.$nextTick(() => this.renderReportCharts());
      }
    },

    toggleDark() {
      this.darkMode = !this.darkMode;
      localStorage.setItem('shanza_dark', String(this.darkMode));
      this.applyThemeAndDir();
      if (this.activeTab === 'overview') {
        this.$nextTick(() => this.renderCharts());
      } else if (this.activeTab === 'reports') {
        this.$nextTick(() => this.renderReportCharts());
      }
    },

    t(key) {
      return (I18N.TEXT[this.lang] && I18N.TEXT[this.lang][key]) || key;
    },

    can(permission) {
      return Boolean(this.user && Array.isArray(this.user.permissions) && this.user.permissions.includes(permission));
    },

    formatMoney(val) {
      const num = Number(val || 0);
      const formatted = num.toLocaleString(this.lang === 'ar' ? 'en-US' : 'en-US', {
        maximumFractionDigits: num % 1 === 0 ? 0 : 2,
      });
      return `${formatted} ${this.t('currency')}`;
    },

    formatDate(val) {
      if (!val) return '—';
      try {
        const d = new Date(val);
        return d.toLocaleString(this.lang === 'ar' ? 'ar-YE-u-nu-latn' : 'en-US', {
          year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
        });
      } catch {
        return String(val);
      }
    },

    statusMeta(status) {
      return I18N.STATUS_LABELS[status] || { ar: status, en: status, badge: 'ts-badge ts-badge-neutral' };
    },

    payStatusMeta(status) {
      return I18N.PAYMENT_STATUS_LABELS[status] || { ar: status, en: status, badge: 'ts-badge ts-badge-neutral' };
    },

    orderTimelineSteps() {
      return [
        { key: 'pending', ar: 'قيد المراجعة', en: 'Pending', icon: 'clock' },
        { key: 'confirmed', ar: 'تم التأكيد', en: 'Confirmed', icon: 'check-circle-2' },
        { key: 'processing', ar: 'قيد التجهيز', en: 'Processing', icon: 'package' },
        { key: 'shipped', ar: 'خرج للتوصيل', en: 'Shipped', icon: 'truck' },
        { key: 'delivered', ar: 'تم التسليم', en: 'Delivered', icon: 'badge-check' },
      ];
    },

    orderTimelineIndex(status) {
      const idx = ['pending', 'confirmed', 'processing', 'shipped', 'delivered'].indexOf(status);
      return idx === -1 ? 0 : idx;
    },

    async navigateFilteredOrders(status = '', paymentStatus = '') {
      this.ordersFilter = { ...this.ordersFilter, status, payment_status: paymentStatus };
      await this.setActiveTab('orders');
    },

    askConfirm({ title, message, confirmLabel, isDestructive = true, onConfirm }) {
      this.confirmModal = {
        open: true,
        title: title || this.t('confirmDeleteTitle'),
        message: message || '',
        confirmLabel: confirmLabel || this.t('confirmDeleteBtn'),
        isDestructive,
        onConfirm,
      };
      this.$nextTick(() => lucide.createIcons());
    },

    async runConfirmModal() {
      const cb = this.confirmModal.onConfirm;
      this.confirmModal.open = false;
      this.confirmModal.onConfirm = null;
      if (typeof cb === 'function') {
        try {
          await cb();
        } catch (e) {
          this.showToast(e.message, 'error');
        }
      }
    },

    payMethodLabel(code) {
      const clean = String(code || '').trim();
      if (!clean) return '—';
      const lower = clean.toLowerCase();
      const acc = (this.paymentAccounts || []).find(
        (a) => a && String(a.method_code || '').trim().toLowerCase() === lower,
      );
      if (acc) {
        return this.lang === 'ar'
          ? (acc.name_ar || acc.name_en || clean)
          : (acc.name_en || acc.name_ar || clean);
      }
      const m = I18N.PAYMENT_METHOD_LABELS[clean] || I18N.PAYMENT_METHOD_LABELS[lower];
      return m ? m[this.lang] : clean;
    },

    supplierPaymentAccountOptions() {
      const active = (this.paymentAccounts || []).filter((a) => a && a.is_active !== false && String(a.method_code || '').trim());
      if (active.length) return active;
      return [{ id: 'fallback-cash', method_code: 'cash', name_ar: 'الدفع عند الاستلام', name_en: 'Cash', account_number: null, is_active: true }];
    },

    paymentAccountOptionLabel(acc) {
      if (!acc) return '—';
      const name = this.lang === 'ar'
        ? (acc.name_ar || acc.name_en || acc.method_code)
        : (acc.name_en || acc.name_ar || acc.method_code);
      const num = String(acc.account_number || '').trim();
      return num ? `${name} — ${num}` : name;
    },

    roleLabel(role) {
      const r = I18N.ROLE_LABELS[role];
      return r ? r[this.lang] : role;
    },

    reasonLabel(reason) {
      const r = I18N.INVENTORY_REASONS[reason];
      return r ? r[this.lang] : reason;
    },

    governorates() {
      return I18N.YEMEN_GOVERNORATES;
    },

    availableGovernorates(includeCurrent = '') {
      const src = (this.allActiveShippingZones && this.allActiveShippingZones.length)
        ? this.allActiveShippingZones
        : (this.shippingZones || []).filter((z) => z && z.is_active !== false);
      const seen = new Set();
      const out = [];
      for (const z of src) {
        const g = String(z.governorate || '').trim();
        if (g && !seen.has(g)) {
          seen.add(g);
          out.push(g);
        }
      }
      const cur = String(includeCurrent || '').trim();
      if (cur && !seen.has(cur)) {
        out.push(cur);
      }
      return out;
    },

    availableDistrictsFor(governorate, includeCurrent = '') {
      const targetGov = String(governorate || '').trim();
      if (!targetGov) return [];
      const src = (this.allActiveShippingZones && this.allActiveShippingZones.length)
        ? this.allActiveShippingZones
        : (this.shippingZones || []).filter((z) => z && z.is_active !== false);
      const seen = new Set();
      const out = [];
      for (const z of src) {
        if (String(z.governorate || '').trim() !== targetGov) continue;
        const d = String(z.district || '').trim();
        if (d && !seen.has(d)) {
          seen.add(d);
          out.push(d);
        }
      }
      const cur = String(includeCurrent || '').trim();
      if (cur && !seen.has(cur)) {
        out.push(cur);
      }
      return out;
    },

    async loadAvailableZones() {
      try {
        const res = await this.api('/api/shipping/zones');
        const rows = res.data || [];
        this.allActiveShippingZones = rows.filter((z) => z && z.is_active !== false);
        if (!this.shippingZones.length) {
          this.shippingZones = rows;
        }
        if (res.default_split) {
          this.deliverySplitPolicy = { ...res.default_split };
        }
      } catch (_) {}
    },

    showToast(message, type = 'success') {
      this.toast = { visible: true, message, type };
      clearTimeout(this._toastTimer);
      this._toastTimer = setTimeout(() => { this.toast.visible = false; }, 3800);
    },

    async api(url, options = {}) {
      const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
      const defaultHeaders = isFormData ? {} : { 'Content-Type': 'application/json' };
      const res = await fetch(url, {
        ...options,
        headers: { ...defaultHeaders, ...(options.headers || {}) },
      });
      if (res.status === 401 && !url.includes('/api/auth/login')) {
        this.user = null;
        throw new Error(this.lang === 'ar' ? 'انتهت الجلسة، يرجى تسجيل الدخول' : 'Session expired');
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        let errMsg = `HTTP ${res.status}`;
        if (typeof data.detail === 'string') {
          errMsg = data.detail;
        } else if (Array.isArray(data.detail)) {
          errMsg = data.detail.map((d) => (typeof d === 'string' ? d : (d?.msg || JSON.stringify(d)))).join(' | ');
        } else if (data.detail && typeof data.detail === 'object') {
          errMsg = data.detail.message || JSON.stringify(data.detail);
        } else if (data.message) {
          errMsg = String(data.message);
        }
        throw new Error(errMsg);
      }
      return data;
    },

    async checkHealthAndSession() {
      this.loadingAuth = true;
      try {
        const health = await fetch('/api/health').then((r) => r.json()).catch(() => ({}));
        this.dbModeBanner = health.db_mode || null;
        const me = await fetch('/api/auth/me');
        if (me.ok) {
          const payload = await me.json();
          this.user = payload.user;
          this.profileForm = {
            full_name: this.user.full_name || '',
            phone: this.user.phone || '',
            avatar_url: this.user.avatar_url || '',
          };
          await this.loadInitialWorkspace();
        }
      } catch (e) {
        console.error(e);
      } finally {
        this.loadingAuth = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async handleLogin() {
      this.loginError = '';
      this.loginLoading = true;
      try {
        const res = await this.api('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify(this.loginForm),
        });
        this.user = res.user;
        this.profileForm = {
          full_name: this.user.full_name || '',
          phone: this.user.phone || '',
          avatar_url: this.user.avatar_url || '',
        };
        this.showToast(this.lang === 'ar' ? `مرحباً ${this.user.full_name}` : `Welcome ${this.user.full_name}`);
        await this.loadInitialWorkspace();
      } catch (e) {
        this.loginError = e.message;
      } finally {
        this.loginLoading = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async handleLogout() {
      clearInterval(this._supportPollTimer);
      clearInterval(this._monitorPollTimer);
      clearInterval(this._trackingPollTimer);
      clearInterval(this._trackingReplayTimer);
      this._trackingPollTimer = null;
      this._trackingReplayTimer = null;
      this.trackingReplayPlaying = false;
      this._monitorPollTimer = null;
      await fetch('/api/auth/logout', { method: 'POST' });
      this.user = null;
      this.loginForm.password = '';
    },

    firstAllowedTab() {
      const candidates = [
        ['overview', () => this.can('dashboard.read')],
        ['orders', () => this.can('orders.read')],
        ['products', () => this.can('catalog.read')],
        ['inventory', () => this.can('inventory.read')],
        ['finance', () => this.can('finance.read')],
        ['payments', () => this.can('payments.read')],
        ['reports', () => this.can('reports.read')],
        ['drivers', () => this.can('drivers.read')],
        ['driver_tracking', () => this.can('drivers.read') || this.can('driver_cashboxes.read')],
        ['driver_cashboxes', () => this.can('driver_cashboxes.read')],
        ['shipping', () => this.can('shipping.read')],
        ['banners', () => this.can('marketing.read')],
        ['notifications', () => this.can('notifications.read')],
        ['customers', () => this.can('customers.read')],
        ['reviews', () => this.can('reviews.read')],
        ['support', () => this.can('support.read')],
        ['settings', () => this.can('settings.read') || this.can('staff.read') || this.can('audit.read')],
      ];
      const match = candidates.find(([, ok]) => ok());
      return match ? match[0] : 'overview';
    },

    async loadInitialWorkspace() {
      await Promise.allSettled([
        this.can('dashboard.read') ? this.loadDashboard() : Promise.resolve(),
        this.can('catalog.read') ? this.loadCategoriesAndBrands() : Promise.resolve(),
        this.can('catalog.read') ? this.loadSuppliers() : Promise.resolve(),
        this.can('shipping.read') ? this.loadAvailableZones() : Promise.resolve(),
        (this.can('drivers.read') || this.can('driver_cashboxes.read')) ? this.loadDrivers().catch(() => {}) : Promise.resolve(),
        this.can('settings.read') ? this.api('/api/settings').then((r) => { this.storeSettings = r.data || []; }).catch(() => {}) : Promise.resolve(),
      ]);
      this.setActiveTab(this.firstAllowedTab());
    },

    sidebarGroupForTab(tab) {
      const map = {
        orders: 'orders',
        shipping: 'orders',
        products: 'products',
        categories: 'products',
        inventory: 'products',
        suppliers: 'products',
        supplier_products: 'products',
        finance: 'finance',
        payments: 'finance',
        reports: 'finance',
        drivers: 'drivers',
        driver_tracking: 'drivers',
        driver_cashboxes: 'drivers',
        banners: 'marketing',
        coupons: 'marketing',
        flash_sales: 'marketing',
        notifications: 'marketing',
        in_app_messages: 'marketing',
        customers: 'crm',
        reviews: 'crm',
        support: 'crm',
      };
      return map[tab] || null;
    },

    isSidebarGroupActive(group) {
      return this.sidebarGroupForTab(this.activeTab) === group;
    },

    toggleSidebarGroup(group) {
      const next = !this.sidebarGroups[group];
      this.sidebarGroups[group] = next;
      try {
        localStorage.setItem('shanza_sidebar_groups', JSON.stringify(this.sidebarGroups));
      } catch (_) {}
      this.$nextTick(() => lucide.createIcons());
    },

    async setActiveTab(tab) {
      this.activeTab = tab;
      this.sidebarOpen = false;
      const parentGroup = this.sidebarGroupForTab(tab);
      if (parentGroup && !this.sidebarGroups[parentGroup]) {
        this.sidebarGroups[parentGroup] = true;
        try {
          localStorage.setItem('shanza_sidebar_groups', JSON.stringify(this.sidebarGroups));
        } catch (_) {}
      }
      clearInterval(this._supportPollTimer);
      clearInterval(this._monitorPollTimer);
      clearInterval(this._trackingPollTimer);
      clearInterval(this._trackingReplayTimer);
      this._trackingPollTimer = null;
      this._trackingReplayTimer = null;
      this.trackingReplayPlaying = false;
      this._monitorPollTimer = null;

      try {
        if (tab === 'overview') await this.loadDashboard();
        else if (tab === 'reports') await this.loadComprehensiveReport();
        else if (tab === 'finance') await this.loadFinanceTab();
        else if (tab === 'orders') await Promise.all([this.loadOrders(), this.loadDrivers().catch(() => {})]);
        else if (tab === 'payments') await Promise.all([this.loadTransfers(), this.loadPaymentAccounts(), this.loadCheckoutPaymentPolicy().catch(() => {}), this.loadDrivers().catch(() => {})]);
        else if (tab === 'products') await Promise.all([this.loadProducts(), this.loadCategoriesAndBrands(), this.loadSuppliers()]);
        else if (tab === 'inventory') await Promise.all([this.loadMovements(), this.loadProducts()]);
        else if (tab === 'categories') await this.loadCategoriesAndBrands();
        else if (tab === 'suppliers') await this.loadSuppliers();
        else if (tab === 'supplier_products') await this.loadSupplierProductsTab();
        else if (tab === 'shipping') await this.loadShippingZones();
        else if (tab === 'drivers' || tab === 'driver_cashboxes') await this.loadDriversTab();
        else if (tab === 'driver_tracking') {
          await this.loadDriverTracking(false);
          this.$nextTick(() => {
            this.initDriverTrackingMap();
            this.syncDriverTrackingMarkers();
            if (this.selectedTrackedDriverId) {
              this.loadTrackedDriverTrail(this.selectedTrackedDriverId);
            } else if (!this._trackingDidInitialFit) {
              this.fitAllTrackedDrivers();
            }
            setTimeout(() => { if (this._trackingMap) this._trackingMap.invalidateSize(); }, 180);
          });
          this.startTrackingPolling();
        }
        else if (tab === 'banners') await this.loadBanners();
        else if (tab === 'coupons') await this.loadCoupons();
        else if (tab === 'flash_sales') await Promise.all([this.loadFlashSales(), this.loadProducts()]);
        else if (tab === 'customers') await this.loadCustomers();
        else if (tab === 'reviews') await this.loadReviews();
        else if (tab === 'support') {
          await Promise.all([this.loadConversations(), this.loadCannedReplies()]);
          this._supportPollTimer = setInterval(() => {
            if (this.activeTab === 'support' && this.user) {
              this.loadConversations(true);
              if (this.activeConv) this.openConversation(this.activeConv.id, true);
            }
          }, 8000);
        }
        else if (tab === 'notifications') await this.loadCampaigns();
        else if (tab === 'in_app_messages') await this.loadInAppMessages();
        else if (tab === 'system_monitor') {
          await this.loadLiveMonitor(false);
          this.startMonitorPolling();
        }
        else if (tab === 'settings') await this.loadSettingsTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      }
      this.$nextTick(() => lucide.createIcons());
    },

    // ==================== 1. DASHBOARD ====================
    async loadDashboard() {
      const res = await this.api(`/api/dashboard/metrics?days=${this.dashboardDays}`);
      this.dashboardData = res;
      this.$nextTick(() => this.renderCharts());
    },

    renderCharts() {
      const textColor = this.darkMode ? '#AFA79D' : '#77716A';
      const gridColor = this.darkMode ? '#3B332A' : '#EAE5DC';
      const primaryColor = this.darkMode ? '#C39A45' : '#654321';
      const successColor = this.darkMode ? '#34A873' : '#27865B';
      const secondaryColor = this.darkMode ? '#D4735B' : '#A64B35';
      const infoColor = this.darkMode ? '#5A94C4' : '#3B729F';
      const errorColor = this.darkMode ? '#E55C5C' : '#D64545';
      const accentColor = this.darkMode ? '#D8B263' : '#C39A45';
      const fontStack = 'GoogleSans, GretaArabic, Cairo, sans-serif';
      const daily = this.dashboardData.charts?.daily_sales || [];

      const revEl = document.getElementById('chartRevenue');
      if (revEl) {
        if (this._revChart) this._revChart.destroy();
        this._revChart = new ApexCharts(revEl, {
          series: [
            { name: this.lang === 'ar' ? 'المبيعات' : 'Revenue', data: daily.map((d) => Number(d.revenue || 0)) },
            { name: this.lang === 'ar' ? 'الطلبات' : 'Orders', data: daily.map((d) => Number(d.orders_count || 0)) },
          ],
          chart: { type: 'area', height: 290, toolbar: { show: false }, background: 'transparent', fontFamily: fontStack },
          colors: [primaryColor, successColor],
          stroke: { curve: 'smooth', width: 2.5 },
          fill: { type: 'gradient', gradient: { opacityFrom: 0.34, opacityTo: 0.04 } },
          xaxis: { categories: daily.map((d) => d.day), labels: { style: { colors: textColor, fontSize: '11px' } } },
          yaxis: [
            { labels: { style: { colors: textColor, fontSize: '11px' } } },
            { opposite: true, labels: { style: { colors: textColor, fontSize: '11px' } } },
          ],
          grid: { borderColor: gridColor, strokeDashArray: 4 },
          dataLabels: { enabled: false },
          legend: { labels: { colors: textColor } },
          theme: { mode: this.darkMode ? 'dark' : 'light' },
        });
        this._revChart.render();
      }

      const statusEl = document.getElementById('chartStatuses');
      const byStatus = this.dashboardData.charts?.orders_by_status || [];
      if (statusEl) {
        if (this._statusChart) this._statusChart.destroy();
        this._statusChart = new ApexCharts(statusEl, {
          series: byStatus.length ? byStatus.map((s) => s.count) : [1],
          labels: byStatus.length ? byStatus.map((s) => this.statusMeta(s.status)[this.lang]) : [this.lang === 'ar' ? 'لا توجد طلبات' : 'No orders'],
          chart: { type: 'donut', height: 265, background: 'transparent', fontFamily: fontStack },
          colors: [accentColor, infoColor, primaryColor, secondaryColor, successColor, errorColor, textColor],
          legend: { position: 'bottom', labels: { colors: textColor } },
          stroke: { colors: [this.darkMode ? '#241F1A' : '#FFFFFF'], width: 2 },
          plotOptions: { pie: { donut: { size: '68%' } } },
          theme: { mode: this.darkMode ? 'dark' : 'light' },
        });
        this._statusChart.render();
      }

      const govEl = document.getElementById('chartGovernorates');
      const byGov = this.dashboardData.charts?.orders_by_governorate || [];
      if (govEl) {
        if (this._govChart) this._govChart.destroy();
        this._govChart = new ApexCharts(govEl, {
          series: [{ name: this.lang === 'ar' ? 'الطلبات' : 'Orders', data: byGov.map((g) => g.orders_count) }],
          chart: { type: 'bar', height: 245, toolbar: { show: false }, background: 'transparent', fontFamily: fontStack },
          colors: [secondaryColor],
          plotOptions: { bar: { borderRadius: 8, horizontal: true } },
          xaxis: { categories: byGov.map((g) => g.governorate), labels: { style: { colors: textColor } } },
          yaxis: { labels: { style: { colors: textColor } } },
          grid: { borderColor: gridColor, strokeDashArray: 4 },
          theme: { mode: this.darkMode ? 'dark' : 'light' },
        });
        this._govChart.render();
      }
    },

    // ==================== 1B. UNIFIED EXECUTIVE REPORTS ====================
    hasActiveReportFilters() {
      const f = this.reportFilter;
      return Boolean(
        f.category_id || f.product_id || f.supplier_id || f.customer_id || f.order_status
        || (f.order_query && f.order_query.trim()) || (f.q && f.q.trim())
      );
    },

    hasReportSearchResults() {
      const s = this.reportSearchSuggestions || {};
      return Boolean(
        (s.products && s.products.length)
        || (s.categories && s.categories.length)
        || (s.suppliers && s.suppliers.length)
        || (s.customers && s.customers.length)
        || (s.recent_orders && s.recent_orders.length)
      );
    },

    onReportSearchInput() {
      clearTimeout(this._reportSearchTimer);
      const term = (this.reportFilter.q || '').trim();
      if (!term) {
        this.reportSearchOpen = false;
        this.reportSearchLoading = false;
        this.reportSearchSuggestions = { categories: [], products: [], suppliers: [], customers: [], recent_orders: [] };
        if (this.comprehensiveReport?.report_meta?.active_filters?.q) {
          this.loadComprehensiveReport();
        }
        return;
      }
      this.reportSearchOpen = true;
      this.reportSearchLoading = true;
      this._reportSearchTimer = setTimeout(async () => {
        try {
          const res = await this.api(`/api/reports/filters?q=${encodeURIComponent(term)}`);
          if (res?.data && (this.reportFilter.q || '').trim() === term) {
            this.reportSearchSuggestions = {
              categories: res.data.categories || [],
              products: res.data.products || [],
              suppliers: res.data.suppliers || [],
              customers: res.data.customers || [],
              recent_orders: res.data.recent_orders || [],
            };
          }
        } catch (_) {
          // ignore transient search errors
        } finally {
          this.reportSearchLoading = false;
        }
      }, 220);
    },

    async selectReportSearchEntity(type, item) {
      if (!item) return;
      const ensureOption = (listKey, entry) => {
        const arr = this.reportFilterOptions[listKey] || [];
        if (!arr.some((x) => x.id === entry.id)) {
          this.reportFilterOptions[listKey] = [entry, ...arr];
        }
      };
      if (type === 'category') {
        ensureOption('categories', item);
        this.reportFilter.category_id = item.id;
        this.reportFilter.product_id = '';
      } else if (type === 'product') {
        ensureOption('products', item);
        this.reportFilter.product_id = item.id;
      } else if (type === 'supplier') {
        ensureOption('suppliers', item);
        this.reportFilter.supplier_id = item.id;
      } else if (type === 'customer') {
        ensureOption('customers', item);
        this.reportFilter.customer_id = item.id;
      } else if (type === 'order') {
        ensureOption('recent_orders', item);
        this.reportFilter.order_query = item.order_number || item.id;
      }
      this.reportFilter.q = '';
      this.reportSearchOpen = false;
      await this.loadComprehensiveReport();
    },

    async submitReportSearch() {
      clearTimeout(this._reportSearchTimer);
      this.reportSearchOpen = false;
      await this.loadComprehensiveReport();
    },

    async clearReportSearch() {
      clearTimeout(this._reportSearchTimer);
      this.reportFilter.q = '';
      this.reportSearchOpen = false;
      this.reportSearchSuggestions = { categories: [], products: [], suppliers: [], customers: [], recent_orders: [] };
      await this.loadComprehensiveReport();
    },

    filteredReportProductsOptions() {
      const prods = this.reportFilterOptions.products || [];
      return prods.filter((p) => {
        if (this.reportFilter.category_id && p.category_id !== this.reportFilter.category_id) return false;
        if (this.reportFilter.supplier_id && p.supplier_id !== this.reportFilter.supplier_id) return false;
        return true;
      });
    },

    toggleAllReportSections(state = true) {
      Object.keys(this.reportVisible).forEach((k) => {
        this.reportVisible[k] = Boolean(state);
      });
      if (state) this.$nextTick(() => this.renderReportCharts());
    },

    toggleReportSuppliers(val = null) {
      this.reportShowSuppliers = val === null ? !this.reportShowSuppliers : Boolean(val);
      localStorage.setItem('shanza_report_show_suppliers', String(this.reportShowSuppliers));
      this.$nextTick(() => lucide.createIcons());
    },

    toggleInvoiceSuppliers(val = null) {
      this.invoiceShowSuppliers = val === null ? !this.invoiceShowSuppliers : Boolean(val);
      localStorage.setItem('shanza_invoice_show_suppliers', String(this.invoiceShowSuppliers));
      this.$nextTick(() => lucide.createIcons());
    },

    hasItemSupplier(item) {
      const name = String(item?.supplier_name || '').trim();
      return Boolean(name && name !== '—' && name !== '-');
    },

    formatSupplierLine(item) {
      if (!this.hasItemSupplier(item)) return '';
      const parts = [String(item.supplier_name).trim()];
      const store = String(item.supplier_store_name || '').trim();
      if (store && store !== parts[0]) parts.push(store);
      const phone = String(item.supplier_phone || '').trim();
      if (phone) parts.push(phone);
      const addr = String(item.supplier_store_address || '').trim();
      if (addr) parts.push(addr);
      return parts.join(' • ');
    },

    summarizeOrderSuppliers(items) {
      const list = Array.isArray(items) ? items : [];
      const byKey = new Map();
      let withSupplierCount = 0;
      for (const it of list) {
        if (!this.hasItemSupplier(it)) continue;
        withSupplierCount += 1;
        const key = String(it.supplier_id || it.supplier_name).trim().toLowerCase();
        if (!byKey.has(key)) {
          byKey.set(key, {
            id: it.supplier_id || key,
            name: String(it.supplier_name).trim(),
            store_name: String(it.supplier_store_name || '').trim(),
            phone: String(it.supplier_phone || '').trim(),
            address: String(it.supplier_store_address || '').trim(),
            items_count: 0,
          });
        }
        byKey.get(key).items_count += 1;
      }
      const suppliers = Array.from(byKey.values());
      const uniqueCount = suppliers.length;
      return {
        suppliers,
        uniqueCount,
        totalItems: list.length,
        withSupplierCount,
        allSameSupplier: uniqueCount === 1 && list.length > 0 && withSupplierCount === list.length,
        isMultiSupplier: uniqueCount > 1,
        isMixedWithStore: uniqueCount >= 1 && withSupplierCount < list.length,
        singleSupplier: uniqueCount === 1 ? suppliers[0] : null,
      };
    },

    async loadReportFilterOptions(force = false) {
      if (this._reportFiltersLoaded && !force) return;
      try {
        const res = await this.api('/api/reports/filters');
        if (res?.data) {
          this.reportFilterOptions = { ...this.reportFilterOptions, ...res.data };
          this._reportFiltersLoaded = true;
        }
      } catch (_) {}
    },

    async setReportPreset(days) {
      this.reportFilter.days = days;
      this.reportFilter.from_date = '';
      this.reportFilter.to_date = '';
      await this.loadComprehensiveReport();
    },

    async resetReportFilters() {
      this.reportFilter.category_id = '';
      this.reportFilter.product_id = '';
      this.reportFilter.supplier_id = '';
      this.reportFilter.customer_id = '';
      this.reportFilter.order_status = '';
      this.reportFilter.order_query = '';
      this.reportFilter.q = '';
      this.reportFilter.from_date = '';
      this.reportFilter.to_date = '';
      this.reportSearchOpen = false;
      this.reportSearchSuggestions = { categories: [], products: [], suppliers: [], customers: [], recent_orders: [] };
      await this.loadComprehensiveReport();
    },

    async loadComprehensiveReport() {
      this.reportLoading = true;
      try {
        await this.loadReportFilterOptions();
        const f = this.reportFilter;
        const qs = new URLSearchParams({ days: String(f.days || 30) });
        if (f.from_date) qs.set('from_date', f.from_date);
        if (f.to_date) qs.set('to_date', f.to_date);
        if (f.category_id) qs.set('category_id', f.category_id);
        if (f.product_id) qs.set('product_id', f.product_id);
        if (f.supplier_id) qs.set('supplier_id', f.supplier_id);
        if (f.customer_id) qs.set('customer_id', f.customer_id);
        if (f.order_status) qs.set('order_status', f.order_status);
        if (f.order_query && f.order_query.trim()) qs.set('order_query', f.order_query.trim());
        if (f.q && f.q.trim()) qs.set('q', f.q.trim());

        const res = await this.api(`/api/reports/comprehensive?${qs.toString()}`);
        this.comprehensiveReport = res;
        this.$nextTick(() => {
          this.renderReportCharts();
          lucide.createIcons();
        });
      } finally {
        this.reportLoading = false;
      }
    },

    renderReportCharts() {
      const el = document.getElementById('reportTrendChart');
      const daily = this.comprehensiveReport?.sections?.executive?.daily_trend || [];
      if (!el) return;
      if (this._reportTrendChart) {
        this._reportTrendChart.destroy();
        this._reportTrendChart = null;
      }
      if (!daily.length) {
        el.innerHTML = `<div class="h-44 flex items-center justify-center text-xs text-[var(--ts-text-tertiary)]">${this.escapeHtml(this.t('emptyData'))}</div>`;
        return;
      }
      const textColor = this.darkMode ? '#AFA79D' : '#655E57';
      const gridColor = this.darkMode ? '#3B332A' : '#EAE5DC';
      const primaryColor = this.darkMode ? '#C39A45' : '#654321';
      const successColor = this.darkMode ? '#34A873' : '#27865B';
      const fontStack = 'GoogleSans, GretaArabic, Cairo, sans-serif';

      this._reportTrendChart = new ApexCharts(el, {
        series: [
          { name: this.lang === 'ar' ? 'المبيعات' : 'Revenue', data: daily.map((d) => Number(d.revenue || 0)) },
          { name: this.lang === 'ar' ? 'عدد الطلبات' : 'Orders', data: daily.map((d) => Number(d.orders_count || 0)) },
        ],
        chart: { type: 'area', height: 240, toolbar: { show: false }, background: 'transparent', fontFamily: fontStack },
        colors: [primaryColor, successColor],
        stroke: { curve: 'smooth', width: 2.5 },
        fill: { type: 'gradient', gradient: { opacityFrom: 0.3, opacityTo: 0.03 } },
        xaxis: { categories: daily.map((d) => d.day), labels: { style: { colors: textColor, fontSize: '10px' } } },
        yaxis: [
          { labels: { style: { colors: textColor, fontSize: '10px' } } },
          { opposite: true, labels: { style: { colors: textColor, fontSize: '10px' } } },
        ],
        grid: { borderColor: gridColor, strokeDashArray: 4 },
        dataLabels: { enabled: false },
        legend: { labels: { colors: textColor } },
        theme: { mode: this.darkMode ? 'dark' : 'light' },
      });
      this._reportTrendChart.render();
    },

    scrollToReportBlock(blockId) {
      const target = document.getElementById(blockId);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    },

    formatDeltaPct(val) {
      if (val === null || val === undefined) return '—';
      const num = Number(val);
      return `${num > 0 ? '+' : ''}${num}%`;
    },

    orderSourceLabel(src) {
      const map = {
        app: { ar: 'تطبيق العملاء', en: 'Mobile App' },
        whatsapp: { ar: 'واتساب', en: 'WhatsApp' },
        admin_manual: { ar: 'إدخال يدوي / كاشير', en: 'Manual / POS' },
      };
      return (map[src] && map[src][this.lang]) || src || '—';
    },

    printExecutiveReport() {
      if (!this.comprehensiveReport) {
        this.showToast(this.lang === 'ar' ? 'انتظر اكتمال تحميل التقرير' : 'Wait for report to load', 'warning');
        return;
      }
      const thermalStyle = document.getElementById('thermalPagePrintStyle');
      if (thermalStyle) thermalStyle.remove();

      let reportStyle = document.getElementById('reportPagePrintStyle');
      if (!reportStyle) {
        reportStyle = document.createElement('style');
        reportStyle.id = 'reportPagePrintStyle';
        document.head.appendChild(reportStyle);
      }
      reportStyle.innerHTML = `
        @page {
          size: A4 portrait !important;
          margin: 11mm !important;
        }
      `;
      const repSec = document.getElementById('reportsSection');
      if (repSec) repSec.classList.add('a4-print-section-active');
      document.body.classList.add('printing-a4-report');

      const cleanup = () => {
        document.body.classList.remove('printing-a4-report');
        if (repSec) repSec.classList.remove('a4-print-section-active');
      };
      window.addEventListener('afterprint', cleanup, { once: true });
      setTimeout(() => {
        window.print();
        setTimeout(cleanup, 1200);
      }, 220);
    },

    // ==================== 1C. ZERO-ERROR FINANCE & DOUBLE-ENTRY ACCOUNTING ====================
    expenseCategoryLabel(cat) {
      const map = {
        operations: { ar: 'تشغيلية وإدارية', en: 'Operations' },
        salaries: { ar: 'رواتب وأجور', en: 'Salaries' },
        rent: { ar: 'إيجار ومقر', en: 'Rent' },
        utilities: { ar: 'كهرباء وإنترنت وفواتير', en: 'Utilities' },
        marketing: { ar: 'تسويق وإعلانات', en: 'Marketing & Ads' },
        packaging: { ar: 'تغليف ومستلزمات شحن', en: 'Packaging' },
        logistics: { ar: 'نقل وشحن خارجي', en: 'Logistics' },
        other: { ar: 'مصروفات أخرى', en: 'Other' },
      };
      return (map[cat] && map[cat][this.lang]) || cat || '—';
    },

    async setFinancePreset(days) {
      this.financeFilter.days = days;
      this.financeFilter.from_date = '';
      this.financeFilter.to_date = '';
      await this.loadFinanceTab();
    },

    async loadFinanceTab() {
      this.financeLoading = true;
      try {
        const f = this.financeFilter;
        const qs = new URLSearchParams({ days: String(f.days || 30) });
        if (f.from_date) qs.set('from_date', f.from_date);
        if (f.to_date) qs.set('to_date', f.to_date);

        const expQs = new URLSearchParams();
        if (f.from_date) expQs.set('from_date', f.from_date);
        if (f.to_date) expQs.set('to_date', f.to_date);

        const [ov, accts, jr, exps, supPay] = await Promise.all([
          this.api(`/api/finance/overview?${qs.toString()}`),
          this.api('/api/finance/accounts'),
          this.api('/api/finance/journal?limit=80'),
          this.api(`/api/finance/expenses?${expQs.toString()}`),
          this.api('/api/finance/suppliers-payable'),
        ]);
        this.financeOverview = ov;
        this.financeAccounts = accts?.data || [];
        this.financeTrialBalance = accts?.trial_balance || { total_debit: 0, total_credit: 0, difference: 0, is_balanced: true };
        this.financeJournal = jr?.data || [];
        this.financeExpenses = exps?.data || [];
        this.financeSupplierPayouts = supPay?.payouts || [];
        if (Array.isArray(supPay?.payment_accounts)) {
          this.paymentAccounts = supPay.payment_accounts;
        }
      } finally {
        this.financeLoading = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    openExpenseModal() {
      this.expenseForm = {
        title: '',
        category: 'operations',
        amount: '',
        payment_method: 'cash',
        expense_date: new Date().toISOString().slice(0, 10),
        reference_no: '',
        notes: '',
      };
      this.showExpenseModal = true;
    },

    async saveExpense() {
      const f = this.expenseForm;
      const amt = Number(f.amount || 0);
      if (!(f.title || '').trim() || !Number.isFinite(amt) || amt <= 0) {
        this.showToast('يرجى إدخال بيان المصروف ومبلغ أكبر من صفر', 'error');
        return;
      }
      this.savingExpense = true;
      try {
        const res = await this.api('/api/finance/expenses', {
          method: 'POST',
          body: JSON.stringify({
            title: f.title.trim(),
            category: f.category || 'operations',
            amount: amt,
            payment_method: f.payment_method || 'cash',
            expense_date: f.expense_date || null,
            reference_no: (f.reference_no || '').trim() || null,
            notes: (f.notes || '').trim() || null,
          }),
        });
        this.showExpenseModal = false;
        this.showToast(`تم تسجيل المصروف ${res?.data?.voucher_no || ''} والقيد المزدوج ${res?.data?.journal_entry_no || ''}`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingExpense = false;
      }
    },

    async voidFinanceExpense(exp) {
      if (!exp || exp.is_voided) return;
      const reason = window.prompt(`سبب عكس وإلغاء سند المصروف (${exp.voucher_no}):`, 'تصحيح خطأ إدخال');
      if (!reason || reason.trim().length < 3) return;
      try {
        const res = await this.api(`/api/finance/expenses/${exp.id}/void`, {
          method: 'POST',
          body: JSON.stringify({ reason: reason.trim() }),
        });
        this.showToast(`تم عكس المصروف بقيد عكسي ${res?.data?.reversal_journal_no || ''}`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      }
    },

    async openSupplierPayoutModal(sup = null) {
      const target = sup || (this.financeOverview?.suppliers_ledger || []).find((s) => Number(s.remaining_payable || 0) > 0);
      if (!target) {
        this.showToast('لا توجد مستحقات مفتوحة للموردين حالياً', 'warning');
        return;
      }
      if (!this.paymentAccounts || !this.paymentAccounts.length) {
        try {
          const spRes = await this.api('/api/finance/suppliers-payable');
          if (Array.isArray(spRes?.payment_accounts)) {
            this.paymentAccounts = spRes.payment_accounts;
          }
        } catch (_) {}
      }
      const opts = this.supplierPaymentAccountOptions();
      const defaultMethod = opts.find((a) => String(a.method_code || '').toLowerCase() === 'cash')?.method_code
        || opts[0]?.method_code
        || 'cash';
      const rem = Number(target.remaining_payable || 0);
      this.supplierPayoutForm = {
        supplier_id: target.id,
        supplier_name: target.name,
        max_remaining: rem,
        amount: rem > 0 ? rem : '',
        payment_method: defaultMethod,
        payment_reference: '',
        payout_date: new Date().toISOString().slice(0, 10),
        notes: '',
      };
      this.showSupplierPayoutModal = true;
    },

    onSupplierPayoutSelected() {
      const sup = (this.financeOverview?.suppliers_ledger || []).find((s) => s.id === this.supplierPayoutForm.supplier_id);
      if (sup) {
        const rem = Number(sup.remaining_payable || 0);
        this.supplierPayoutForm.supplier_name = sup.name;
        this.supplierPayoutForm.max_remaining = rem;
        this.supplierPayoutForm.amount = rem > 0 ? rem : '';
      }
    },

    async saveSupplierPayout() {
      const f = this.supplierPayoutForm;
      const amt = Number(f.amount || 0);
      if (!f.supplier_id || !Number.isFinite(amt) || amt <= 0) {
        this.showToast('يرجى اختيار المورد وإدخال مبلغ سداد صحيح', 'error');
        return;
      }
      if (f.max_remaining > 0 && amt > f.max_remaining + 0.001) {
        this.showToast(`مبلغ السداد يتجاوز المتبقي المستحق للمورد (${this.formatMoney(f.max_remaining)})`, 'error');
        return;
      }
      this.savingSupplierPayout = true;
      try {
        const res = await this.api('/api/finance/suppliers-payable/payout', {
          method: 'POST',
          body: JSON.stringify({
            supplier_id: f.supplier_id,
            amount: amt,
            payment_method: f.payment_method || 'cash',
            payment_reference: (f.payment_reference || '').trim() || null,
            payout_date: f.payout_date || null,
            notes: (f.notes || '').trim() || null,
          }),
        });
        this.showSupplierPayoutModal = false;
        this.showToast(`تم صرف سند المورد ${res?.data?.voucher_no || ''} والقيد المزدوج ${res?.data?.journal_entry_no || ''}`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingSupplierPayout = false;
      }
    },

    async voidSupplierPayout(sp) {
      if (!sp || sp.is_voided) return;
      const reason = window.prompt(`سبب عكس وإلغاء سند سداد المورد (${sp.voucher_no}):`, 'تصحيح خطأ إدخال');
      if (!reason || reason.trim().length < 3) return;
      try {
        const res = await this.api(`/api/finance/suppliers-payable/payouts/${sp.id}/void`, {
          method: 'POST',
          body: JSON.stringify({ reason: reason.trim() }),
        });
        this.showToast(`تم عكس سند المورد بقيد عكسي ${res?.data?.reversal_journal_no || ''}`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      }
    },

    openJournalModal() {
      this.journalForm = {
        description: '',
        entry_date: new Date().toISOString().slice(0, 10),
        lines: [
          { account_code: '5100', debit: '', credit: '', memo: '' },
          { account_code: '1010', debit: '', credit: '', memo: '' },
        ],
      };
      this.showJournalModal = true;
    },

    addJournalLine() {
      this.journalForm.lines.push({ account_code: '1010', debit: '', credit: '', memo: '' });
    },

    removeJournalLine(idx) {
      if (this.journalForm.lines.length <= 2) return;
      this.journalForm.lines.splice(idx, 1);
    },

    journalFormTotals() {
      let dr = 0;
      let cr = 0;
      (this.journalForm.lines || []).forEach((ln) => {
        dr += Number(ln.debit || 0) || 0;
        cr += Number(ln.credit || 0) || 0;
      });
      dr = Math.round(dr * 100) / 100;
      cr = Math.round(cr * 100) / 100;
      const diff = Math.round((dr - cr) * 100) / 100;
      return { dr, cr, diff, balanced: dr > 0 && diff === 0 };
    },

    async saveJournalEntry() {
      const f = this.journalForm;
      const totals = this.journalFormTotals();
      if (!(f.description || '').trim()) {
        this.showToast('يرجى إدخال شرح القيد المحاسبي', 'error');
        return;
      }
      if (!totals.balanced) {
        this.showToast(`القيد غير متوازن! الفرق: ${this.formatMoney(Math.abs(totals.diff))}`, 'error');
        return;
      }
      this.savingJournal = true;
      try {
        const res = await this.api('/api/finance/journal', {
          method: 'POST',
          body: JSON.stringify({
            description: f.description.trim(),
            entry_date: f.entry_date || null,
            entry_type: 'manual',
            lines: f.lines.map((ln) => ({
              account_code: ln.account_code,
              debit: Number(ln.debit || 0) || 0,
              credit: Number(ln.credit || 0) || 0,
              memo: (ln.memo || '').trim() || null,
            })),
          }),
        });
        this.showJournalModal = false;
        this.showToast(`تم ترحيل القيد المزدوج ${res?.data?.entry_no || ''} بنجاح (متوازن 100%)`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingJournal = false;
      }
    },

    async reverseJournalEntry(je) {
      if (!je || je.is_reversed) return;
      const reason = window.prompt(`سبب إنشاء قيد عكسي للقيد (${je.entry_no}):`, 'تصحيح قيد محاسبي');
      if (!reason || reason.trim().length < 3) return;
      try {
        const res = await this.api(`/api/finance/journal/${je.id}/reverse`, {
          method: 'POST',
          body: JSON.stringify({ reason: reason.trim() }),
        });
        this.showToast(`تم ترحيل القيد العكسي ${res?.data?.entry_no || ''}`);
        await this.loadFinanceTab();
      } catch (e) {
        this.showToast(e.message, 'error');
      }
    },

    printFinanceStatement() {
      if (!this.financeOverview) {
        this.showToast('انتظر تحميل البيانات المالية أولاً', 'warning');
        return;
      }
      const thermalStyle = document.getElementById('thermalPagePrintStyle');
      if (thermalStyle) thermalStyle.remove();
      let reportStyle = document.getElementById('reportPagePrintStyle');
      if (!reportStyle) {
        reportStyle = document.createElement('style');
        reportStyle.id = 'reportPagePrintStyle';
        document.head.appendChild(reportStyle);
      }
      reportStyle.innerHTML = `@page { size: A4 portrait !important; margin: 10mm !important; }`;
      const finSec = document.getElementById('financeSection');
      if (finSec) finSec.classList.add('a4-print-section-active');
      document.body.classList.add('printing-a4-report');
      const cleanup = () => {
        document.body.classList.remove('printing-a4-report');
        if (finSec) finSec.classList.remove('a4-print-section-active');
      };
      window.addEventListener('afterprint', cleanup, { once: true });
      setTimeout(() => {
        window.print();
        setTimeout(cleanup, 1200);
      }, 220);
    },

    exportFinanceCsv() {
      const ov = this.financeOverview;
      if (!ov) return;
      const inc = ov.income_statement || {};
      const tr = ov.treasury || {};
      const la = ov.liabilities_and_assets || {};
      const rows = [
        ['التقرير المالي والمحاسبي — SHANZA', `الفترة: ${ov.period?.from || ''} -> ${ov.period?.to || ''}`],
        [],
        ['=== قائمة الدخل ===', 'المبلغ (ر.ي)'],
        ['إجمالي مبيعات البضائع', inc.product_sales_gross || 0],
        ['خصومات وكوبونات', -(inc.discounts_total || 0)],
        ['صافي مبيعات البضائع', inc.net_product_sales || 0],
        ['حصة الإدارة من التوصيل', inc.platform_delivery_revenue || 0],
        ['إجمالي الإيراد التشغيلي الصافي', inc.total_net_revenue || 0],
        ['تكلفة البضاعة المباعة (COGS)', -(inc.cogs_total || 0)],
        ['مجمل الربح', inc.gross_profit || 0],
        ['المصروفات التشغيلية', -(inc.operating_expenses_total || 0)],
        ['صافي الربح المحاسبي', inc.net_profit || 0],
        [],
        ['=== موقف الخزينة والسيولة ===', 'المبلغ (ر.ي)'],
        ['الخزينة النقدية (الكاش)', tr.cash_treasury_balance || 0],
        ['البنوك والمحافظ الإلكترونية', tr.bank_wallet_balance || 0],
        ['إجمالي السيولة الفعلية', tr.total_liquid_treasury || 0],
        ['نقدية COD بيد الكباتن', tr.in_driver_cashboxes || 0],
        ['حوالات بانتظار المطابقة', tr.awaiting_verification_total || 0],
        ['مستحقات الموردين المتبقية', la.supplier_payable_remaining || 0],
        ['مستحقات الكباتن المتبقية', la.drivers_payable_remaining || 0],
        ['قيمة المخزون بالتكلفة', la.inventory_cost_value || 0],
      ];
      const csv = '\uFEFF' + rows.map((r) => r.map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(',')).join('\n');
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `shanza-finance-${ov.period?.from || 'report'}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    },

    exportReportCsv() {
      const rep = this.comprehensiveReport;
      if (!rep || !rep.sections) {
        this.showToast(this.lang === 'ar' ? 'لا توجد بيانات للتصدير بعد' : 'No report data to export', 'warning');
        return;
      }
      const esc = (v) => {
        const s = String(v ?? '').replace(/"/g, '""');
        return `"${s}"`;
      };
      const rows = [];
      const lh = rep.letterhead || {};
      const meta = rep.report_meta || {};
      rows.push([lh.name_ar || 'SHANZA', lh.tagline || '']);
      rows.push(['رقم التقرير', meta.report_id || '', 'أعدّه', meta.prepared_by?.full_name || '']);
      rows.push(['من تاريخ', meta.period?.from || '', 'إلى تاريخ', meta.period?.to || '']);
      const af = meta.active_filters || {};
      if (af.has_filters) {
        rows.push([
          'فلاتر التقرير',
          af.category_name ? `التصنيف: ${af.category_name}` : '',
          af.product_name ? `الصنف/المنتج: ${af.product_name}` : '',
          af.supplier_name && this.reportShowSuppliers ? `المورد: ${af.supplier_name}` : '',
          af.customer_name ? `العميل: ${af.customer_name}` : '',
          af.order_status ? `حالة الطلب: ${this.statusMeta(af.order_status).ar}` : '',
          af.order_query ? `الطلب: ${af.order_query}` : '',
          af.q ? `بحث شامل: ${af.q}` : '',
        ]);
      }
      rows.push([]);

      const sec = rep.sections;
      if (sec.filtered_detail && (sec.filtered_detail.items_ledger || []).length) {
        const fd = sec.filtered_detail;
        rows.push(['=== كشف الطلبات والأصناف التفصيلي المطابق ===']);
        if (this.reportShowSuppliers) {
          rows.push(['رقم الطلب', 'التاريخ', 'العميل', 'المحافظة', 'الصنف/المنتج', 'SKU', 'التصنيف', 'المورد', 'متجر المورد', 'هاتف المورد', 'عنوان المورد', 'الكمية', 'سعر الوحدة', 'الإجمالي', 'حالة الطلب']);
          (fd.items_ledger || []).forEach((it) =>
            rows.push([
              it.order_number,
              it.created_at,
              it.customer_name,
              it.governorate,
              it.product_name,
              it.sku || '',
              it.category_name,
              it.supplier_name || '',
              it.supplier_store_name || '',
              it.supplier_phone || '',
              it.supplier_store_address || '',
              it.quantity,
              it.unit_price,
              it.line_total,
              this.statusMeta(it.order_status).ar,
            ])
          );
        } else {
          rows.push(['رقم الطلب', 'التاريخ', 'العميل', 'المحافظة', 'الصنف/المنتج', 'SKU', 'التصنيف', 'الكمية', 'سعر الوحدة', 'الإجمالي', 'حالة الطلب']);
          (fd.items_ledger || []).forEach((it) =>
            rows.push([
              it.order_number,
              it.created_at,
              it.customer_name,
              it.governorate,
              it.product_name,
              it.sku || '',
              it.category_name,
              it.quantity,
              it.unit_price,
              it.line_total,
              this.statusMeta(it.order_status).ar,
            ])
          );
        }
        rows.push([]);
      }
      if (sec.executive) {
        const e = sec.executive;
        rows.push(['=== 1. الملخص التنفيذي والمبيعات ===']);
        rows.push(['إجمالي المبيعات المعتمدة', e.gross_revenue, 'عدد الطلبات', e.total_orders, 'متوسط قيمة الطلب', e.avg_order_value, 'نسبة التسليم %', e.delivery_rate_pct]);
        if (e.profit_visible) {
          rows.push(['تكلفة البضاعة المباعة', e.total_cogs, 'صافي الربح التقديري', e.estimated_profit, 'هامش الربح %', e.profit_margin_pct]);
        }
        rows.push([]);
      }
      if (sec.orders) {
        rows.push(['=== 2. تفاصيل الطلبات حسب الحالة ===']);
        rows.push(['الحالة', 'العدد', 'الإجمالي']);
        (sec.orders.by_status || []).forEach((r) => rows.push([this.statusMeta(r.status).ar, r.orders_count, r.total_amount]));
        rows.push([]);
      }
      if (sec.payments) {
        rows.push(['=== 3. المدفوعات والحوالات ===']);
        rows.push(['الوسيلة', 'الطلبات', 'الإيراد', 'مدفوع', 'بانتظار التأكيد']);
        (sec.payments.by_method || []).forEach((r) => rows.push([this.payMethodLabel(r.payment_method), r.orders_count, r.revenue, r.paid_count, r.awaiting_count]));
        rows.push([]);
      }
      if (sec.shipping) {
        rows.push(['=== 4. الطلبات والشحن حسب المحافظات ===']);
        rows.push(['المحافظة', 'الطلبات', 'تم التسليم', 'الإيراد', 'إيراد الشحن']);
        (sec.shipping.by_governorate || []).forEach((r) => rows.push([r.governorate, r.orders_count, r.delivered_count, r.revenue, r.shipping_collected]));
        rows.push([]);
      }
      if (sec.catalog) {
        rows.push(['=== 5. الأكثر مبيعاً (المنتجات) ===']);
        rows.push(['المنتج', 'SKU', 'التصنيف', 'المخزون', 'الكمية المباعة', 'إجمالي المبيعات']);
        (sec.catalog.top_products || []).forEach((p) => rows.push([p.name_ar || p.name, p.sku || '', p.category_name_ar || p.category_name || '', p.stock, p.units_sold, p.gross_sales]));
        rows.push(['=== 6. أداء الموردين ===']);
        rows.push(['المورد', 'المتجر', 'الأصناف', 'المخزون', 'الوحدات المباعة', 'الإيراد']);
        (sec.catalog.suppliers || []).forEach((s) => rows.push([s.name, s.store_name, s.products_count, s.total_stock, s.units_sold, s.revenue]));
        rows.push([]);
      }
      if (sec.inventory) {
        rows.push(['=== 7. حركات المخزون حسب السبب ===']);
        rows.push(['السبب', 'عدد الحركات', 'وارد (+)', 'صادر (-)']);
        (sec.inventory.movements_by_reason || []).forEach((m) => rows.push([this.reasonLabel(m.reason), m.movements_count, m.units_in, m.units_out]));
        rows.push([]);
      }
      if (sec.marketing) {
        rows.push(['=== 8. التسويق والكوبونات ===']);
        rows.push(['الكود', 'النوع', 'القيمة', 'استخدامات الفترة', 'الخصم الممنوح']);
        (sec.marketing.top_coupons || []).forEach((c) => rows.push([c.code, c.discount_type, c.discount_value, c.period_uses, c.period_discount]));
        rows.push([]);
      }
      if (sec.customers && sec.customers.top_customers) {
        rows.push(['=== 9. أفضل العملاء ===']);
        rows.push(['العميل', 'الهاتف', 'الطلبات', 'إجمالي الإنفاق']);
        sec.customers.top_customers.forEach((c) => rows.push([c.full_name, c.phone || '', c.orders_count, c.total_spent]));
      }

      const csvContent = '\uFEFF' + rows.map((r) => r.map(esc).join(',')).join('\n');
      const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${meta.report_id || 'SHANZA-Report'}.csv`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      this.showToast(this.lang === 'ar' ? 'تم تصدير ملف التقرير بنجاح' : 'Report CSV exported');
    },

    // ==================== 2. ORDERS ====================
    async loadOrders(page = this.ordersPagination.page) {
      const qs = new URLSearchParams({ page, page_size: this.ordersPagination.page_size });
      Object.entries(this.ordersFilter).forEach(([k, v]) => { if (v) qs.set(k, v); });
      const res = await this.api(`/api/orders?${qs.toString()}`);
      this.orders = res.data;
      this.ordersPagination = res.pagination;
    },

    async openOrderDrawer(orderId) {
      const res = await this.api(`/api/orders/${orderId}`);
      this.selectedOrderDetail = res;
      this.statusTransitionForm = {
        status: (res.allowed_next_statuses && res.allowed_next_statuses[0]) || '',
        note: '',
      };
      if (!this.drivers.length && this.can('drivers.read')) {
        this.loadDrivers().catch(() => {});
      }
      this.deliveryForm = {
        driver_id: res.data.driver_id || '',
        assigned_driver_name: res.data.assigned_driver_name || '',
        assigned_driver_phone: res.data.assigned_driver_phone || '',
        driver_delivery_fee: res.data.driver_fee_percent != null || Number(res.data.driver_delivery_fee || 0) > 0
          ? Number(res.data.driver_delivery_fee || 0)
          : '',
        tracking_number: res.data.tracking_number || '',
        admin_notes: res.data.admin_notes || '',
      };
      this.showOrderDrawer = true;
      this.$nextTick(() => {
        lucide.createIcons();
        setTimeout(() => this.initOrderDeliveryMap(), 100);
      });
    },

    yemenGovernorateCenter(gov) {
      const centers = {
        'صنعاء': [15.3694, 44.1910],
        'أمانة العاصمة': [15.3694, 44.1910],
        'عدن': [12.7855, 45.0187],
        'الحديدة': [14.7978, 42.9545],
        'تعز': [13.5789, 44.0178],
        'إب': [13.9759, 44.1709],
        'حضرموت': [14.5425, 49.1242],
        'ذمار': [14.5426, 44.4051],
        'مأرب': [15.4622, 45.3258],
        'عمران': [15.6594, 43.9439],
        'حجة': [15.6917, 43.6028],
        'المحويت': [15.4701, 43.5448],
        'صعدة': [16.9402, 43.7639],
        'البيضاء': [13.9852, 45.5727],
        'لحج': [13.0578, 44.8831],
        'أبين': [13.1287, 45.3806],
        'الضالع': [13.6957, 44.7314],
        'شبوة': [14.5378, 46.8316],
        'المهرة': [16.2079, 52.1760],
        'ريمة': [14.6881, 43.7131],
        'الجوف': [16.2000, 44.8000],
        'سقطرى': [12.6486, 54.0189],
      };
      return centers[(gov || '').trim()] || [15.3694, 44.1910];
    },

    hasOrderCoords(orderData) {
      const addr = orderData?.shipping_address;
      if (!addr) return false;
      const lat = Number(addr.latitude);
      const lng = Number(addr.longitude);
      return Number.isFinite(lat) && Number.isFinite(lng) && (lat !== 0 || lng !== 0);
    },

    _buildTileLayer(layerKey) {
      if (typeof L === 'undefined') return null;
      if (layerKey === 'satellite') {
        const imagery = L.tileLayer(
          'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 18, maxZoom: 19, attribution: '© Esri World Imagery' }
        );
        const labels = L.tileLayer(
          'https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 18, maxZoom: 19 }
        );
        return L.layerGroup([imagery, labels]);
      }
      if (layerKey === 'topo') {
        return L.tileLayer(
          'https://services.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 18, maxZoom: 19, attribution: '© Esri World Topo' }
        );
      }
      return L.tileLayer(
        'https://services.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
        { maxNativeZoom: 18, maxZoom: 19, attribution: '© Esri World Street Map' }
      );
    },

    _createShanzaPinIcon() {
      return L.divIcon({
        className: 'shanza-map-pin',
        iconSize: [38, 46],
        iconAnchor: [19, 44],
        popupAnchor: [0, -40],
        html: `<svg width="38" height="46" viewBox="0 0 38 46" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M19 1C9.06 1 1 9.06 1 19C1 32.5 19 45 19 45C19 45 37 32.5 37 19C37 9.06 28.94 1 19 1Z" fill="#654321" stroke="#FFFFFF" stroke-width="2.5"/>
          <circle cx="19" cy="18.5" r="7" fill="#C39A45" stroke="#FFFFFF" stroke-width="2"/>
        </svg>`,
      });
    },

    async initOrderDeliveryMap() {
      const container = document.getElementById('orderDeliveryMap');
      if (!container || typeof L === 'undefined') return;
      const orderData = this.selectedOrderDetail?.data;
      const addr = orderData?.shipping_address || {};

      if (this._orderMap) {
        this._orderMap.remove();
        this._orderMap = null;
        this._orderMapMarker = null;
        this._orderMapAccuracy = null;
      }

      const exact = this.hasOrderCoords(orderData);
      let coords = exact
        ? [Number(addr.latitude), Number(addr.longitude)]
        : this.yemenGovernorateCenter(addr.city);
      let zoom = exact ? 17 : 13;

      this._orderMapCenter = coords;
      this._orderMapZoom = zoom;

      const map = L.map(container, { zoomControl: true, attributionControl: false }).setView(coords, zoom);
      const tile = this._buildTileLayer(this._orderMapLayer);
      if (tile) tile.addTo(map);

      const pin = L.marker(coords, { icon: this._createShanzaPinIcon() }).addTo(map);
      const safeName = this.escapeHtml(addr.full_name || orderData?.customer_name || 'العميل');
      const safeCity = this.escapeHtml(addr.city || '');
      const safeState = this.escapeHtml(addr.state || '');
      const safeLine1 = this.escapeHtml(addr.address_line1 || '');
      const safeLine2 = this.escapeHtml(addr.address_line2 || '');
      const popupLines = [
        `<strong>${safeName}</strong>`,
        `${safeCity}${safeState ? ' - ' + safeState : ''}`,
        safeLine1,
        safeLine2 ? `المعلم: ${safeLine2}` : '',
      ].filter(Boolean).join('<br>');
      pin.bindPopup(`<div dir="rtl" style="font-size:11px;line-height:1.5">${popupLines}</div>`).openPopup();

      if (exact) {
        this._orderMapAccuracy = L.circle(coords, {
          radius: 35,
          color: '#654321',
          fillColor: '#C39A45',
          fillOpacity: 0.16,
          weight: 1.5,
        }).addTo(map);
      } else if (addr.city) {
        try {
          const query = [addr.state, addr.city, 'اليمن'].filter(Boolean).join(' ');
          const resp = await fetch(`https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates?f=json&countryCode=YEM&langCode=AR&maxLocations=1&SingleLine=${encodeURIComponent(query)}`);
          const data = await resp.json();
          const hit = data?.candidates?.[0];
          if (hit?.location && this._orderMap === map) {
            const gLat = Number(hit.location.y);
            const gLon = Number(hit.location.x);
            if (Number.isFinite(gLat) && Number.isFinite(gLon)) {
              coords = [gLat, gLon];
              zoom = addr.state ? 14 : 13;
              this._orderMapCenter = coords;
              this._orderMapZoom = zoom;
              map.setView(coords, zoom);
              pin.setLatLng(coords);
            }
          }
        } catch (_) {}
      }

      this._orderMap = map;
      this._orderMapTile = tile;
      this._orderMapMarker = pin;
      setTimeout(() => map.invalidateSize(), 120);
    },

    setOrderMapLayer(layerKey) {
      this._orderMapLayer = layerKey;
      if (!this._orderMap || typeof L === 'undefined') return;
      if (this._orderMapTile) this._orderMap.removeLayer(this._orderMapTile);
      this._orderMapTile = this._buildTileLayer(layerKey);
      if (this._orderMapTile) this._orderMapTile.addTo(this._orderMap);
    },

    recenterOrderMap() {
      if (this._orderMap && this._orderMapCenter) {
        this._orderMap.flyTo(this._orderMapCenter, this._orderMapZoom, { duration: 0.5 });
        if (this._orderMapMarker) this._orderMapMarker.openPopup();
      }
    },

    async copyOrderCoords() {
      const addr = this.selectedOrderDetail?.data?.shipping_address;
      if (!addr || addr.latitude == null || addr.longitude == null) return;
      const text = `${Number(addr.latitude).toFixed(6)}, ${Number(addr.longitude).toFixed(6)}`;
      try {
        await navigator.clipboard.writeText(text);
        this.showToast(`تم نسخ الإحداثيات: ${text}`);
      } catch (_) {
        this.showToast(text);
      }
    },

    openOrderExternalMap(provider = 'google') {
      const addr = this.selectedOrderDetail?.data?.shipping_address;
      if (!addr || addr.latitude == null || addr.longitude == null) return;
      const lat = Number(addr.latitude).toFixed(6);
      const lng = Number(addr.longitude).toFixed(6);
      const url = provider === 'osm'
        ? `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lng}#map=18/${lat}/${lng}`
        : `https://www.google.com/maps/search/?api=1&query=${lat},${lng}`;
      window.open(url, '_blank', 'noopener,noreferrer');
    },

    async openProductDetailView(item) {
      if (!item) return;
      this.activeProductDetail = { ...item };
      this.showProductDetailViewModal = true;
      if (item.product_id) {
        try {
          const res = await this.api(`/api/products/${item.product_id}`);
          if (res?.data) {
            this.activeProductDetail = {
              ...res.data,
              ...item,
              current_product_stock: res.data.stock ?? item.current_product_stock,
            };
          }
        } catch (_) {}
      }
      this.$nextTick(() => lucide.createIcons());
    },

    async submitOrderStatusTransition(nextStatus) {
      if (!this.selectedOrderDetail) return;
      const orderId = this.selectedOrderDetail.data.id;
      await this.api(`/api/orders/${orderId}/status`, {
        method: 'PUT',
        body: JSON.stringify({ status: nextStatus, note: this.statusTransitionForm.note || null }),
      });
      this.showToast(this.lang === 'ar' ? 'تم تحديث حالة الطلب وإشعار العميل' : 'Order status updated');
      await Promise.all([this.openOrderDrawer(orderId), this.loadOrders(), this.loadDashboard()]);
    },

    onOrderDriverSelected() {
      const did = this.deliveryForm?.driver_id;
      if (!did) return;
      const drv = (this.drivers || []).find((d) => d.id === did);
      if (drv) {
        this.deliveryForm.assigned_driver_name = drv.full_name || '';
        this.deliveryForm.assigned_driver_phone = drv.phone || '';
        // Recompute default suggested fee when switching driver
        this.deliveryForm.driver_delivery_fee = '';
      }
    },

    orderDeliverySplitPreview() {
      const order = this.selectedOrderDetail?.data;
      const shipping = Number(order?.shipping_cost || 0);
      const rawOverride = this.deliveryForm?.driver_delivery_fee;
      if (rawOverride !== '' && rawOverride !== null && rawOverride !== undefined) {
        const drvFee = Math.max(0, Number(rawOverride) || 0);
        const platFee = Math.max(0, Math.round((shipping - drvFee) * 100) / 100);
        const pct = shipping > 0 ? Math.min(100, Math.round((drvFee / shipping) * 10000) / 100) : 0;
        return { shipping, driverFee: drvFee, platformFee: platFee, driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
      }
      const did = this.deliveryForm?.driver_id;
      const drv = did ? (this.drivers || []).find((d) => d.id === did) : null;
      if (drv && drv.commission_mode === 'fixed' && drv.commission_value != null) {
        const drvFee = Math.min(shipping, Math.max(0, Number(drv.commission_value)));
        const platFee = Math.max(0, Math.round((shipping - drvFee) * 100) / 100);
        const pct = shipping > 0 ? Math.round((drvFee / shipping) * 10000) / 100 : 0;
        return { shipping, driverFee: drvFee, platformFee: platFee, driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
      }
      if (drv && drv.commission_mode === 'percentage' && drv.commission_value != null) {
        const pct = Math.max(0, Math.min(100, Number(drv.commission_value)));
        const drvFee = Math.round(shipping * (pct / 100) * 100) / 100;
        const platFee = Math.max(0, Math.round((shipping - drvFee) * 100) / 100);
        return { shipping, driverFee: drvFee, platformFee: platFee, driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
      }
      const sug = this.selectedOrderDetail?.suggested_delivery_split;
      if (sug) {
        return {
          shipping,
          driverFee: Number(sug.driver_delivery_fee || 0),
          platformFee: Number(sug.platform_delivery_fee || 0),
          driverPct: Number(sug.driver_fee_percent ?? 80),
          platformPct: Number(sug.platform_fee_percent ?? 20),
        };
      }
      const pct = Number(this.deliverySplitPolicy?.driver_share_percent ?? 80);
      const drvFee = Math.round(shipping * (pct / 100) * 100) / 100;
      return { shipping, driverFee: drvFee, platformFee: Math.max(0, Math.round((shipping - drvFee) * 100) / 100), driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
    },

    async saveOrderDelivery() {
      if (!this.selectedOrderDetail) return;
      const orderId = this.selectedOrderDetail.data.id;
      const rawFee = this.deliveryForm.driver_delivery_fee;
      const body = {
        driver_id: this.deliveryForm.driver_id || '',
        assigned_driver_name: this.deliveryForm.assigned_driver_name || null,
        assigned_driver_phone: this.deliveryForm.assigned_driver_phone || null,
        driver_delivery_fee: (rawFee === '' || rawFee === null || rawFee === undefined) ? null : Number(rawFee),
        tracking_number: this.deliveryForm.tracking_number || null,
        admin_notes: this.deliveryForm.admin_notes || null,
      };
      await this.api(`/api/orders/${orderId}/delivery`, {
        method: 'PUT',
        body: JSON.stringify(body),
      });
      this.showToast(this.lang === 'ar' ? 'تم حفظ بيانات التوصيل والموصل وتقسيم الرسوم' : 'Delivery details saved');
      await Promise.all([this.openOrderDrawer(orderId), this.loadOrders(), this.loadDrivers().catch(() => {})]);
    },

    openManualOrderModal() {
      this.manualMapSearch = '';
      this.manualMapSearchResults = [];
      const avail = this.availableGovernorates();
      if (avail.length && !avail.includes(this.manualOrderForm.governorate)) {
        this.manualOrderForm.governorate = avail[0];
        this.manualOrderForm.district = '';
      }
      if (!this.allActiveShippingZones.length) {
        this.loadAvailableZones();
      }
      this.showManualOrderModal = true;
      this.$nextTick(() => {
        lucide.createIcons();
        setTimeout(() => this.initManualOrderMap(), 120);
      });
    },

    initManualOrderMap() {
      const container = document.getElementById('manualOrderMap');
      if (!container || typeof L === 'undefined') return;
      if (this._manualMap) {
        this._manualMap.remove();
        this._manualMap = null;
        this._manualMapMarker = null;
      }
      const hasCoords = this.manualOrderForm.latitude != null && this.manualOrderForm.longitude != null;
      const center = hasCoords
        ? [Number(this.manualOrderForm.latitude), Number(this.manualOrderForm.longitude)]
        : this.yemenGovernorateCenter(this.manualOrderForm.governorate);
      const map = L.map(container, { zoomControl: true, attributionControl: false }).setView(center, hasCoords ? 16 : 13);
      const tile = this._buildTileLayer(this._manualMapLayer);
      if (tile) tile.addTo(map);
      const marker = L.marker(center, { draggable: true, icon: this._createShanzaPinIcon() }).addTo(map);

      marker.on('dragend', () => {
        const pos = marker.getLatLng();
        this.setManualOrderLocation(pos.lat, pos.lng, true);
      });
      map.on('click', (e) => {
        this.setManualOrderLocation(e.latlng.lat, e.latlng.lng, true);
      });

      this._manualMap = map;
      this._manualMapTile = tile;
      this._manualMapMarker = marker;
      setTimeout(() => map.invalidateSize(), 120);
    },

    setManualMapLayer(layerKey) {
      this._manualMapLayer = layerKey;
      if (!this._manualMap || typeof L === 'undefined') return;
      if (this._manualMapTile) this._manualMap.removeLayer(this._manualMapTile);
      this._manualMapTile = this._buildTileLayer(layerKey);
      if (this._manualMapTile) this._manualMapTile.addTo(this._manualMap);
    },

    onManualOrderGovernorateChange() {
      if (this._manualMap && this.manualOrderForm.latitude == null) {
        const center = this.yemenGovernorateCenter(this.manualOrderForm.governorate);
        this._manualMap.flyTo(center, 13, { duration: 0.4 });
        if (this._manualMapMarker) this._manualMapMarker.setLatLng(center);
      }
    },

    async setManualOrderLocation(lat, lng, shouldReverseGeocode = false) {
      this.manualOrderForm.latitude = Number(lat.toFixed(6));
      this.manualOrderForm.longitude = Number(lng.toFixed(6));
      if (this._manualMapMarker) this._manualMapMarker.setLatLng([lat, lng]);
      if (this._manualMap) this._manualMap.panTo([lat, lng]);
      if (!shouldReverseGeocode) return;
      try {
        const resp = await fetch(`https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/reverseGeocode?f=json&location=${lng},${lat}&langCode=AR`);
        const data = await resp.json();
        const a = data?.address || {};
        const street = [a.Address || a.StreetName, a.Neighborhood].filter(Boolean).join(' - ');
        const district = a.District || a.Subregion || '';
        const landmark = a.PlaceName && a.PlaceName !== a.District && a.PlaceName !== a.City ? a.PlaceName : '';
        if (!this.manualOrderForm.address_line1 && street) this.manualOrderForm.address_line1 = street;
        if (!this.manualOrderForm.district && district) this.manualOrderForm.district = district;
        if (!this.manualOrderForm.address_line2 && landmark) this.manualOrderForm.address_line2 = landmark;
      } catch (_) {}
    },

    async searchManualOrderMap() {
      const q = (this.manualMapSearch || '').trim();
      if (!q) return;
      try {
        const fullQ = `${q} ${this.manualOrderForm.governorate || ''}`.trim();
        const resp = await fetch(`https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates?f=json&countryCode=YEM&langCode=AR&maxLocations=5&SingleLine=${encodeURIComponent(fullQ)}`);
        const data = await resp.json();
        const hits = (data?.candidates || []).map((c) => ({
          display_name: c.address,
          lat: c.location?.y,
          lon: c.location?.x,
        })).filter((h) => h.lat != null && h.lon != null);
        this.manualMapSearchResults = hits;
        if (!this.manualMapSearchResults.length) {
          this.showToast('لم يتم العثور على نتائج مطابقة، جرّب اسماً أقصر أو حرّك الدبوس يدوياً', 'warning');
        }
      } catch (_) {
        this.showToast('تعذر البحث عبر الخريطة', 'error');
      }
    },

    pickManualSearchResult(res) {
      const lat = Number(res.lat);
      const lng = Number(res.lon);
      this.manualMapSearchResults = [];
      if (Number.isFinite(lat) && Number.isFinite(lng)) {
        if (this._manualMap) this._manualMap.setView([lat, lng], 17);
        this.setManualOrderLocation(lat, lng, true);
      }
    },

    locateManualOrderGPS() {
      if (!navigator.geolocation) {
        this.showToast('المتصفح لا يدعم تحديد الموقع GPS', 'warning');
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          const lat = pos.coords.latitude;
          const lng = pos.coords.longitude;
          if (this._manualMap) this._manualMap.setView([lat, lng], 17);
          this.setManualOrderLocation(lat, lng, true);
          this.showToast(`تم تحديد موقعك بدقة ±${Math.round(pos.coords.accuracy)} م`);
        },
        () => this.showToast('تعذر الحصول على إذن الموقع من المتصفح', 'warning'),
        { enableHighAccuracy: true, timeout: 10000 }
      );
    },

    addManualOrderItem() {
      this.manualOrderForm.items.push({ product_id: '', product_name: '', price: 0, quantity: 1 });
    },

    onManualProductPicked(idx) {
      const item = this.manualOrderForm.items[idx];
      const prod = this.products.find((p) => p.id === item.product_id);
      if (prod) {
        item.product_name = prod.name_ar || prod.name;
        item.price = Number(prod.sale_price ?? prod.price ?? 0);
      }
    },

    async submitManualOrder() {
      await this.api('/api/orders', {
        method: 'POST',
        body: JSON.stringify(this.manualOrderForm),
      });
      this.showManualOrderModal = false;
      this.manualOrderForm = {
        customer_name: '', customer_phone: '', governorate: 'صنعاء', district: '', address_line1: '', address_line2: '',
        latitude: null, longitude: null,
        payment_method: 'cash', payment_reference: '', coupon_code: '', source: 'whatsapp', notes: '',
        items: [{ product_id: '', product_name: '', price: 0, quantity: 1 }],
      };
      this.showToast(this.lang === 'ar' ? 'تم إنشاء الطلب وتخصيص المخزون بنجاح' : 'Order created');
      await Promise.all([this.loadOrders(), this.loadDashboard()]);
    },

    async printInvoice(orderOrId = null, autoPrint = false) {
      try {
        if (orderOrId) {
          const id = typeof orderOrId === 'object' ? orderOrId.id : orderOrId;
          if (!this.selectedOrderDetail || this.selectedOrderDetail.data?.id !== id) {
            const res = await this.api(`/api/orders/${id}`);
            this.selectedOrderDetail = res;
          }
        }
        if (!this.selectedOrderDetail) return;
        this.showInvoiceModal = true;
        this.$nextTick(() => {
          lucide.createIcons();
          if (autoPrint) {
            setTimeout(() => this.triggerPrint(), 300);
          }
        });
      } catch (e) {
        this.showToast(e.message || 'تعذر تحميل بيانات الفاتورة', 'error');
      }
    },

    triggerPrint() {
      const receiptEl = document.getElementById('printableInvoiceArea');
      if (!receiptEl) {
        window.print();
        return;
      }

      // Calculate exact receipt height in millimeters: (px * 25.4 / 96) + 4mm safety buffer
      const heightMm = Math.ceil(receiptEl.offsetHeight * 0.2646) + 4;

      // Dynamically inject exact @page size so Chrome/Safari print preview
      // adapts the paper canvas directly to 80mm x {heightMm}mm without A4 fallback!
      let styleEl = document.getElementById('thermalPagePrintStyle');
      if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = 'thermalPagePrintStyle';
        document.head.appendChild(styleEl);
      }
      styleEl.innerHTML = `
        @page {
          size: 80mm ${heightMm}mm !important;
          margin: 0 !important;
        }
      `;

      setTimeout(() => {
        window.print();
      }, 80);
    },

    // ==================== 3. PAYMENTS ====================
    async loadTransfers(page = this.transfersPagination.page) {
      const qs = new URLSearchParams({ page, page_size: 20 });
      if (this.transfersFilter.payment_status) qs.set('payment_status', this.transfersFilter.payment_status);
      if (this.transfersFilter.payment_method) qs.set('payment_method', this.transfersFilter.payment_method);
      if (this.transfersFilter.search?.trim()) qs.set('search', this.transfersFilter.search.trim());
      if (this.transfersFilter.driver_id) qs.set('driver_id', this.transfersFilter.driver_id);
      const res = await this.api(`/api/payments/transfers?${qs.toString()}`);
      this.transfers = res.data;
      if (res.pagination) this.transfersPagination = res.pagination;
    },

    clearTransfersSearch() {
      this.transfersFilter.search = '';
      this.transfersFilter.driver_id = '';
      this.loadTransfers(1);
    },

    async deletePaymentAccount(acc) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف وسيلة الدفع' : 'Delete Payment Account',
        message: this.lang === 'ar' ? `هل تريد حذف وسيلة الدفع "${acc.name_ar}"؟` : `Delete "${acc.name_en}"?`,
        onConfirm: async () => {
          await this.api(`/api/payments/accounts/${acc.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف وسيلة الدفع' : 'Payment account deleted');
          await this.loadPaymentAccounts();
        },
      });
    },

    openVerifyModal(order, status) {
      this.verifyModal = { open: true, order, payment_status: status, note: '' };
    },

    async confirmCashPayment(order) {
      if (!order?.id) return;
      this.askConfirm({
        title: 'تأكيد استلام الدفع عند الاستلام',
        message: `هل تم استلام مبلغ ${this.formatMoney(order.total)} نقداً للطلب ${order.order_number || ''}؟`,
        confirmLabel: 'تأكيد الاستلام',
        isDestructive: false,
        onConfirm: async () => {
          await this.api(`/api/payments/transfers/${order.id}/verify`, {
            method: 'POST',
            body: JSON.stringify({ payment_status: 'paid', note: 'تم استلام المبلغ نقداً عند التسليم' }),
          });
          this.showToast('تم تأكيد استلام الدفع عند الاستلام بنجاح');
          const tasks = [this.loadTransfers(), this.loadOrders(), this.loadDashboard(), this.loadDrivers().catch(() => {})];
          if (this.showOrderDrawer && this.selectedOrderDetail?.data?.id === order.id) {
            tasks.push(this.openOrderDrawer(order.id));
          }
          await Promise.all(tasks);
        },
      });
    },

    async submitVerifyPayment() {
      const m = this.verifyModal;
      await this.api(`/api/payments/transfers/${m.order.id}/verify`, {
        method: 'POST',
        body: JSON.stringify({ payment_status: m.payment_status, note: m.note }),
      });
      m.open = false;
      this.showToast(this.lang === 'ar' ? 'تم توثيق قرار مراجعة الدفع' : 'Payment decision saved');
      const tasks = [this.loadTransfers(), this.loadOrders(), this.loadDashboard(), this.loadDrivers().catch(() => {})];
      if (this.showOrderDrawer && this.selectedOrderDetail?.data?.id === m.order.id) {
        tasks.push(this.openOrderDrawer(m.order.id));
      }
      await Promise.all(tasks);
    },

    async loadPaymentAccounts() {
      const res = await this.api('/api/payments/accounts');
      this.paymentAccounts = res.data;
    },

    async loadCheckoutPaymentPolicy() {
      const res = await this.api('/api/payments/checkout-policy');
      if (res?.data) {
        this.checkoutPaymentPolicy = {
          min_order_amount: Number(res.data.min_order_amount ?? 1000),
          cod_max_enabled: res.data.cod_max_enabled !== false,
          cod_max_amount: Number(res.data.cod_max_amount ?? 5000),
        };
      }
    },

    async saveCheckoutPaymentPolicy() {
      const p = this.checkoutPaymentPolicy || {};
      const minAmt = Math.max(0, Number(p.min_order_amount || 0));
      const codEnabled = Boolean(p.cod_max_enabled);
      const codMax = Math.max(0, Number(p.cod_max_amount || 0));
      if (codEnabled && codMax <= 0) {
        this.showToast(this.lang === 'ar' ? 'يرجى إدخال حد أعلى للدفع عند الاستلام أكبر من صفر' : 'COD max amount must be > 0', 'error');
        return;
      }
      if (codEnabled && codMax < minAmt) {
        this.showToast(this.lang === 'ar' ? 'الحد الأعلى للدفع عند الاستلام يجب أن يكون أكبر من أو يساوي الحد الأدنى للطلب' : 'COD max must be >= min order amount', 'error');
        return;
      }
      this.savingCheckoutPaymentPolicy = true;
      try {
        const res = await this.api('/api/payments/checkout-policy', {
          method: 'PUT',
          body: JSON.stringify({
            min_order_amount: minAmt,
            cod_max_enabled: codEnabled,
            cod_max_amount: codMax,
          }),
        });
        if (res?.data) {
          this.checkoutPaymentPolicy = { ...res.data };
        }
        this.showToast(this.lang === 'ar' ? 'تم حفظ ضوابط الطلبات وسقف الكاش بنجاح' : 'Checkout payment policy saved');
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingCheckoutPaymentPolicy = false;
      }
    },

    openPaymentAccountModal(acc = null) {
      this.showPaymentAccountUrlInput = false;
      this.paymentAccountForm = acc
        ? { ...acc, icon_url: acc.icon_url || '' }
        : { method_code: '', name_ar: '', name_en: '', account_name: 'SHANZA Store', account_number: '', icon_url: '', instructions_ar: '', instructions_en: '', requires_receipt: true, sort_order: 10, is_active: true };
      this.showPaymentAccountModal = true;
    },

    async savePaymentAccount() {
      if (this.uploadState.active && this.uploadState.slot === 'payment-icons') {
        this.showToast(this.lang === 'ar' ? 'انتظر اكتمال رفع أيقونة وسيلة الدفع...' : 'Please wait for icon upload to finish...', 'warning');
        return;
      }
      const f = {
        ...this.paymentAccountForm,
        icon_url: (this.paymentAccountForm.icon_url || '').trim() || null,
      };
      const isEdit = Boolean(f.id);
      await this.api(isEdit ? `/api/payments/accounts/${f.id}` : '/api/payments/accounts', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify(f),
      });
      this.showPaymentAccountModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ حساب الدفع' : 'Payment account saved');
      await this.loadPaymentAccounts();
    },

    // ==================== 4. PRODUCTS & INVENTORY ====================
    async loadProducts(page = this.productsPagination.page) {
      const qs = new URLSearchParams({ page, page_size: this.productsPagination.page_size });
      Object.entries(this.productsFilter).forEach(([k, v]) => { if (v && v !== 'all') qs.set(k, v); });
      const res = await this.api(`/api/products?${qs.toString()}`);
      this.products = res.data;
      this.productsPagination = res.pagination;
    },

    _cleanAttrToken(raw) {
      return String(raw || '').trim().replace(/^["'“”‘’«»`\s]+|["'“”‘’«»`\s]+$/g, '');
    },

    _splitAttrValues(rawVal) {
      if (rawVal === null || rawVal === undefined) return [];
      const arr = Array.isArray(rawVal) ? rawVal : [rawVal];
      const out = [];
      for (const item of arr) {
        const parts = String(item || '').split(/[,،;؛\n]+/);
        for (const p of parts) {
          const clean = this._cleanAttrToken(p);
          if (clean && !out.includes(clean)) out.push(clean);
        }
      }
      return out;
    },

    _isColorAttrKey(key) {
      const k = String(key || '').trim().toLowerCase();
      return ['color', 'colors', 'colour', 'colours', 'اللون', 'الوان', 'الألوان'].includes(k);
    },

    _normalizeColorLookup(text) {
      return this._cleanAttrToken(text)
        .toLowerCase()
        .replace(/[أإآ]/g, 'ا')
        .replace(/ة/g, 'ه')
        .replace(/ى/g, 'ي')
        .replace(/^ال/, '');
    },

    _guessColorHex(name) {
      const raw = String(name || '').trim();
      if (/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(raw)) return raw.toUpperCase();
      const norm = this._normalizeColorLookup(raw);
      for (const p of this.colorPresets) {
        if (this._normalizeColorLookup(p.name) === norm || p.en.toLowerCase() === raw.toLowerCase()) {
          return p.hex;
        }
      }
      if (norm.includes('عناب') || norm.includes('نبيت') || norm.includes('برغند') || raw.toLowerCase().includes('burgundy') || raw.toLowerCase().includes('maroon')) return '#722F37';
      if (norm.includes('سماو') || norm.includes('لبن') || raw.toLowerCase().includes('sky') || raw.toLowerCase().includes('cyan')) return '#38BDF8';
      if (norm.includes('كحل') || raw.toLowerCase().includes('navy')) return '#1E3A8A';
      if (norm.includes('تيتان') || raw.toLowerCase().includes('titanium')) return '#878681';
      if (norm.includes('ذهب') || raw.toLowerCase().includes('gold')) return '#D4AF37';
      if (norm.includes('فض') || raw.toLowerCase().includes('silver')) return '#CBD5E1';
      if (norm.includes('ابيض') || raw.toLowerCase().includes('white')) return '#FFFFFF';
      if (norm.includes('اسود') || raw.toLowerCase().includes('black')) return '#111827';
      if (norm.includes('احمر') || raw.toLowerCase().includes('red')) return '#DC2626';
      if (norm.includes('ازرق') || raw.toLowerCase().includes('blue')) return '#2563EB';
      if (norm.includes('اخضر') || raw.toLowerCase().includes('green')) return '#16A34A';
      if (norm.includes('اصفر') || raw.toLowerCase().includes('yellow')) return '#FACC15';
      if (norm.includes('برتق') || raw.toLowerCase().includes('orange')) return '#F97316';
      if (norm.includes('ورد') || norm.includes('زهر') || raw.toLowerCase().includes('pink')) return '#EC4899';
      if (norm.includes('بنفسج') || norm.includes('موف') || raw.toLowerCase().includes('purple')) return '#8B5CF6';
      if (norm.includes('بن') || norm.includes('قهو') || norm.includes('عود') || raw.toLowerCase().includes('brown')) return '#654321';
      if (norm.includes('بيج') || norm.includes('جمل') || raw.toLowerCase().includes('beige')) return '#D6C2A5';
      if (norm.includes('كريم') || norm.includes('عاج') || raw.toLowerCase().includes('cream')) return '#FAF5E8';
      if (norm.includes('رماد') || norm.includes('رصاص') || raw.toLowerCase().includes('grey') || raw.toLowerCase().includes('gray')) return '#6B7280';
      return '#654321';
    },

    hasProductColor(name) {
      const target = this._cleanAttrToken(name);
      return this.productColors.some((c) => c.name === target);
    },

    togglePresetColor(preset) {
      const idx = this.productColors.findIndex((c) => c.name === preset.name);
      if (idx >= 0) {
        this.productColors.splice(idx, 1);
      } else {
        this.productColors.push({ name: preset.name, hex: preset.hex, images: [] });
      }
      this.$nextTick(() => lucide.createIcons());
    },

    addCustomColor() {
      const names = this._splitAttrValues(this.customColorName);
      if (!names.length) return;
      for (const cname of names) {
        if (!this.hasProductColor(cname)) {
          const hex = this.customColorHex && this.customColorHex !== '#722F37'
            ? this.customColorHex
            : this._guessColorHex(cname);
          this.productColors.push({ name: cname, hex, images: [] });
        }
      }
      this.customColorName = '';
      this.$nextTick(() => lucide.createIcons());
    },

    removeProductColor(idx) {
      this.productColors.splice(idx, 1);
    },

    toggleColorImage(colorIdx, imgUrl) {
      const col = this.productColors[colorIdx];
      if (!col || !imgUrl) return;
      const imgs = Array.isArray(col.images) ? [...col.images] : [];
      const pos = imgs.indexOf(imgUrl);
      if (pos >= 0) {
        imgs.splice(pos, 1);
      } else {
        imgs.push(imgUrl);
      }
      col.images = imgs;
    },

    isColorImageLinked(colorObj, imgUrl) {
      return Array.isArray(colorObj?.images) && colorObj.images.includes(imgUrl);
    },

    applyQuickSizePreset(presetVals) {
      const idx = this.productAttrRows.findIndex((r) => ['المقاس', 'المقاسات', 'size', 'sizes'].includes(String(r.key || '').trim().toLowerCase()));
      if (idx >= 0) {
        this.productAttrRows[idx].val = presetVals;
      } else {
        this.productAttrRows.push({ key: 'المقاس', val: presetVals });
      }
    },

    async openProductModal(prod = null) {
      this.showImageUrlInput = false;
      this.customImageUrl = '';
      this.customColorName = '';
      this.productFormError = '';
      this.savingProduct = false;
      if (!this.suppliers.length) {
        try { await this.loadSuppliers(); } catch (_) {}
      }
      if (prod) {
        const detail = await this.api(`/api/products/${prod.id}`);
        const rawImgs = Array.isArray(detail.data.images)
          ? detail.data.images.filter((u) => typeof u === 'string' && u.length > 1)
          : [];
        const thumb = detail.data.thumbnail || rawImgs[0] || '';
        const mergedImgs = thumb && !rawImgs.includes(thumb) ? [thumb, ...rawImgs] : rawImgs;
        this.productForm = {
          ...detail.data,
          category_id: detail.data.category_id || '',
          brand_id: detail.data.brand_id || '',
          supplier_id: detail.data.supplier_id || '',
          is_yemeni: Boolean(detail.data.is_yemeni),
          thumbnail: thumb,
          images: mergedImgs,
        };
        this.productVariations = detail.variations || [];
        const attrs = detail.data.attributes || {};
        const colorMedia = detail.data.color_media || {};
        const colorsList = [];
        const otherRows = [];
        for (const [k, v] of Object.entries(attrs)) {
          if (this._isColorAttrKey(k)) {
            for (const cname of this._splitAttrValues(v)) {
              const meta = colorMedia[cname] || {};
              colorsList.push({
                name: cname,
                hex: meta.hex || this._guessColorHex(cname),
                images: Array.isArray(meta.images) ? [...meta.images] : [],
              });
            }
          } else {
            const vals = this._splitAttrValues(v);
            otherRows.push({ key: k, val: vals.join(', ') });
          }
        }
        for (const [cname, meta] of Object.entries(colorMedia)) {
          if (!colorsList.some((c) => c.name === cname)) {
            colorsList.push({
              name: cname,
              hex: meta?.hex || this._guessColorHex(cname),
              images: Array.isArray(meta?.images) ? [...meta.images] : [],
            });
          }
        }
        this.productColors = colorsList;
        this.productAttrRows = otherRows;
        this.variationForm = { sku: '', price: this.productForm.price || 0, sale_price: null, stock: 10, image_url: '', color: colorsList[0]?.name || '', size: '', attrText: '' };
      } else {
        this.productForm = {
          sku: '', name: '', name_ar: '', name_en: '', description_ar: '', description_en: '',
          price: 0, sale_price: null, cost_price: 0, category_id: '', brand_id: '', supplier_id: '',
          stock: 10, low_stock_threshold: 10, has_variations: false,
          thumbnail: '', images: [], is_featured: false, is_yemeni: false, is_active: true,
        };
        this.productColors = [];
        this.productAttrRows = [];
        this.productVariations = [];
        this.variationForm = { sku: '', price: 0, sale_price: null, stock: 10, image_url: '', color: '', size: '', attrText: '' };
      }
      this.showProductModal = true;
      this.pendingProductUploads = [];
      this.$nextTick(() => lucide.createIcons());
    },

    displayMediaUrl(url, slotKey = '') {
      if (slotKey && this.uploadState.active && this.uploadState.slot === slotKey) {
        const activePreview = this.localPreviewUrls[`slot:${slotKey}`];
        if (activePreview) return activePreview;
      }
      const cleanUrl = String(url || '').trim();
      if (cleanUrl && this.localPreviewUrls[cleanUrl]) {
        return this.localPreviewUrls[cleanUrl];
      }
      if (!cleanUrl && slotKey && this.localPreviewUrls[`slot:${slotKey}`]) {
        return this.localPreviewUrls[`slot:${slotKey}`];
      }
      return cleanUrl;
    },

    _createInstantPreview(slotKey, file) {
      try {
        if (!file || typeof URL === 'undefined' || !URL.createObjectURL) return '';
        const key = `slot:${slotKey}`;
        const prev = this.localPreviewUrls[key];
        const blobUrl = URL.createObjectURL(file);
        this.localPreviewUrls = { ...this.localPreviewUrls, [key]: blobUrl };
        if (prev && prev.startsWith('blob:') && !Object.values(this.localPreviewUrls).includes(prev)) {
          try { URL.revokeObjectURL(prev); } catch (_) {}
        }
        return blobUrl;
      } catch (_) {
        return '';
      }
    },

    _bindPreviewToUrl(slotKey, remoteUrl) {
      const slotPreview = this.localPreviewUrls[`slot:${slotKey}`];
      const next = { ...this.localPreviewUrls };
      delete next[`slot:${slotKey}`];
      if (remoteUrl && slotPreview) {
        next[remoteUrl] = slotPreview;
      }
      this.localPreviewUrls = next;
    },

    _clearSlotPreview(slotKey) {
      const key = `slot:${slotKey}`;
      if (!(key in this.localPreviewUrls)) return;
      const prev = this.localPreviewUrls[key];
      const next = { ...this.localPreviewUrls };
      delete next[key];
      this.localPreviewUrls = next;
      if (prev && prev.startsWith('blob:') && !Object.values(next).includes(prev)) {
        try { URL.revokeObjectURL(prev); } catch (_) {}
      }
    },

    _parseXhrUploadPayload(status, rawText) {
      if (status === 401) {
        this.user = null;
        throw new Error(this.lang === 'ar' ? 'انتهت جلسة الدخول، يرجى تسجيل الدخول مجدداً' : 'Session expired');
      }
      if (status === 413) {
        throw new Error(
          this.lang === 'ar'
            ? 'حجم الصورة يتجاوز الحد المسموح على الخادم (4MB)، يرجى اختيار صورة أصغر'
            : 'Image exceeds the 4MB server limit'
        );
      }
      let data = {};
      if (rawText) {
        try {
          data = JSON.parse(rawText);
        } catch {
          data = {};
        }
      }
      if (status < 200 || status >= 300) {
        let msg = typeof data.detail === 'string' ? data.detail : '';
        if (!msg && Array.isArray(data.detail)) {
          msg = data.detail.map((d) => (typeof d === 'string' ? d : (d?.msg || ''))).filter(Boolean).join(' | ');
        }
        throw new Error(msg || (this.lang === 'ar' ? `فشل رفع الصورة (HTTP ${status})` : `Upload failed (HTTP ${status})`));
      }
      if (!data.url) {
        throw new Error(this.lang === 'ar' ? 'لم يُرجع الخادم رابط الصورة بعد الرفع' : 'Server returned no image URL');
      }
      return data;
    },

    _uploadFormDataWithProgress(formData, onProgress = null) {
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/uploads/image', true);
        xhr.timeout = 45000;
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable && ev.total > 0 && typeof onProgress === 'function') {
            const pct = Math.min(92, Math.max(20, Math.round(20 + (ev.loaded / ev.total) * 72)));
            onProgress(pct);
          }
        };
        xhr.onload = () => {
          try {
            if (typeof onProgress === 'function') onProgress(98);
            resolve(this._parseXhrUploadPayload(xhr.status, xhr.responseText || ''));
          } catch (err) {
            reject(err);
          }
        };
        xhr.onerror = () => {
          reject(new Error(this.lang === 'ar' ? 'تعذر الاتصال بالخادم أثناء رفع الصورة، حاول مجدداً' : 'Network error during upload'));
        };
        xhr.ontimeout = () => {
          reject(new Error(this.lang === 'ar' ? 'انتهت مهلة رفع الصورة، حاول بصورة أصغر أو تحقق من الإنترنت' : 'Upload timed out'));
        };
        xhr.send(formData);
      });
    },

    async _parseUploadResponse(res) {
      const rawText = await res.text().catch(() => '');
      return this._parseXhrUploadPayload(res.status, rawText);
    },

    async _prepareImageForUpload(file, { maxDimension = 1440, maxUploadBytes = 1.2 * 1024 * 1024 } = {}) {
      if (!file) throw new Error(this.lang === 'ar' ? 'لم يتم اختيار ملف' : 'No file selected');
      const extMatch = String(file.name || '').toLowerCase().match(/\.([a-z0-9]+)$/);
      const ext = extMatch ? `.${extMatch[1]}` : '';
      const allowedExts = ['.jpg', '.jpeg', '.png', '.webp', '.gif'];
      const isImageMime = String(file.type || '').startsWith('image/');
      if (!isImageMime && !allowedExts.includes(ext)) {
        throw new Error(
          this.lang === 'ar'
            ? 'الملف المختار ليس صورة مدعومة (استخدم JPG أو PNG أو WEBP)'
            : 'Unsupported file type (use JPG, PNG, or WEBP)'
        );
      }

      // Preserve animated GIFs and tiny already-optimized images (< 140 KB)
      if ((ext === '.gif' || file.size <= 140 * 1024) && allowedExts.includes(ext)) {
        return file;
      }

      // Fast client-side resize + WebP compression (preserves transparency, 5-15x smaller than PNG)
      try {
        const objectUrl = URL.createObjectURL(file);
        const img = await new Promise((resolve, reject) => {
          const el = new Image();
          el.onload = () => resolve(el);
          el.onerror = () => reject(new Error('decode_failed'));
          el.src = objectUrl;
        });
        URL.revokeObjectURL(objectUrl);

        let width = img.naturalWidth || img.width;
        let height = img.naturalHeight || img.height;
        if (!width || !height) throw new Error('decode_failed');

        const scale = Math.min(1, maxDimension / Math.max(width, height));
        width = Math.max(1, Math.round(width * scale));
        height = Math.max(1, Math.round(height * scale));

        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) throw new Error('canvas_unavailable');
        ctx.clearRect(0, 0, width, height);
        ctx.drawImage(img, 0, 0, width, height);

        const baseName = String(file.name || 'image').replace(/\.[^.]+$/, '') || 'image';
        for (const quality of [0.84, 0.72, 0.58]) {
          let blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/webp', quality));
          let outExt = 'webp';
          let outType = 'image/webp';
          if (!blob) {
            ctx.globalCompositeOperation = 'destination-over';
            ctx.fillStyle = '#FFFFFF';
            ctx.fillRect(0, 0, width, height);
            ctx.globalCompositeOperation = 'source-over';
            blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality));
            outExt = 'jpg';
            outType = 'image/jpeg';
          }
          if (blob && (blob.size <= maxUploadBytes || quality === 0.58)) {
            if (blob.size > 4 * 1024 * 1024) {
              throw new Error(
                this.lang === 'ar'
                  ? 'حجم الصورة ما زال أكبر من 4MB بعد الضغط، يرجى اختيار صورة أصغر'
                  : 'Image still exceeds 4MB after compression'
              );
            }
            if (blob.size >= file.size && allowedExts.includes(ext) && file.size <= 3.5 * 1024 * 1024) {
              return file;
            }
            return new File([blob], `${baseName}.${outExt}`, { type: outType });
          }
        }
      } catch (err) {
        if (err && err.message && err.message !== 'decode_failed' && err.message !== 'canvas_unavailable') {
          throw err;
        }
        if (!allowedExts.includes(ext)) {
          throw new Error(
            this.lang === 'ar'
              ? 'صيغة الصورة غير مدعومة (المسموح: JPG, PNG, WEBP, GIF)'
              : 'Unsupported image format (use JPG, PNG, WEBP, GIF)'
          );
        }
        if (file.size > 4 * 1024 * 1024) {
          throw new Error(
            this.lang === 'ar'
              ? 'حجم الصورة يتجاوز الحد المسموح (4MB)'
              : 'Image exceeds maximum size (4MB)'
          );
        }
      }
      return file;
    },

    async _uploadSingleMedia({ file, bucket = 'general', slotKey = '', onUploaded, onError }) {
      const isAr = this.lang === 'ar';
      const slot = slotKey || bucket;
      this._createInstantPreview(slot, file);
      if (bucket === 'banner-images') this.bannerModalError = '';
      this.uploadState = {
        active: true,
        slot,
        bucket,
        percent: 8,
        message: isAr ? 'جاري ضغط الصورة وتجهيزها...' : 'Optimizing image...',
        error: '',
        fileName: file.name,
      };
      try {
        const preparedFile = await this._prepareImageForUpload(file);
        this.uploadState = {
          ...this.uploadState,
          percent: 20,
          message: isAr ? 'جاري الرفع 20%...' : 'Uploading 20%...',
        };
        const fd = new FormData();
        fd.append('file', preparedFile);
        fd.append('bucket', bucket);
        const data = await this._uploadFormDataWithProgress(fd, (pct) => {
          this.uploadState = {
            ...this.uploadState,
            percent: pct,
            message: pct >= 95
              ? (isAr ? 'جاري الحفظ في قاعدة البيانات...' : 'Saving to database...')
              : (isAr ? `جاري الرفع ${pct}%...` : `Uploading ${pct}%...`),
          };
        });
        this._bindPreviewToUrl(slot, data.url);
        if (typeof onUploaded === 'function') onUploaded(data);
        this.uploadState = {
          active: false,
          slot,
          bucket,
          percent: 100,
          message: isAr ? `تم رفع الصورة بنجاح (${file.name})` : `Image uploaded (${file.name})`,
          error: '',
          fileName: file.name,
        };
        this.showToast(isAr ? 'تم رفع الصورة بنجاح' : 'Image uploaded');
        return data;
      } catch (e) {
        this._clearSlotPreview(slot);
        const msg = e?.message || (isAr ? 'تعذر رفع الصورة' : 'Image upload failed');
        this.uploadState = { active: false, slot, bucket, percent: 0, message: '', error: msg, fileName: file.name };
        if (bucket === 'banner-images') this.bannerModalError = msg;
        if (typeof onError === 'function') onError(msg);
        this.showToast(msg, 'error');
        return null;
      }
    },

    async uploadImageFile(event, targetObj, targetField, bucket = 'general') {
      const file = event.target.files?.[0];
      if (!file) return;
      try {
        await this._uploadSingleMedia({
          file,
          bucket,
          slotKey: bucket,
          onUploaded: (data) => { targetObj[targetField] = data.url; },
        });
      } finally {
        event.target.value = '';
      }
    },

    async uploadProductImages(event) {
      const files = Array.from(event.target.files || []);
      if (!files.length) return;
      const isAr = this.lang === 'ar';
      this.pendingProductUploads = files.map((f, i) => ({
        id: `${Date.now()}_${i}`,
        name: f.name,
        previewUrl: typeof URL !== 'undefined' && URL.createObjectURL ? URL.createObjectURL(f) : '',
        percent: 5,
      }));
      this.uploadState = {
        active: true,
        slot: 'product-images',
        bucket: 'product-images',
        percent: 5,
        message: isAr ? `جاري تجهيز ${files.length} صورة...` : `Preparing ${files.length} image(s)...`,
        error: '',
        fileName: files[0]?.name || '',
      };
      try {
        const uploadedUrls = [];
        for (let idx = 0; idx < files.length; idx++) {
          const file = files[idx];
          const pend = this.pendingProductUploads[idx];
          const preparedFile = await this._prepareImageForUpload(file);
          const fd = new FormData();
          fd.append('file', preparedFile);
          fd.append('bucket', 'product-images');
          const data = await this._uploadFormDataWithProgress(fd, (pct) => {
            if (pend) pend.percent = pct;
            const totalPct = Math.round(((idx * 100) + pct) / files.length);
            this.uploadState = {
              ...this.uploadState,
              percent: totalPct,
              message: isAr
                ? `جاري رفع صورة ${idx + 1} من ${files.length} (${pct}%)...`
                : `Uploading ${idx + 1}/${files.length} (${pct}%)...`,
            };
          });
          if (pend?.previewUrl) {
            this.localPreviewUrls = { ...this.localPreviewUrls, [data.url]: pend.previewUrl };
          }
          uploadedUrls.push(data.url);
          if (pend) pend.percent = 100;
        }
        const existing = Array.isArray(this.productForm.images) ? this.productForm.images : [];
        this.productForm.images = [...existing, ...uploadedUrls];
        if (!this.productForm.thumbnail && uploadedUrls.length) {
          this.productForm.thumbnail = uploadedUrls[0];
        }
        this.pendingProductUploads = [];
        this.uploadState = {
          active: false,
          slot: 'product-images',
          bucket: 'product-images',
          percent: 100,
          message: isAr ? `تم رفع ${uploadedUrls.length} صورة بنجاح` : `${uploadedUrls.length} image(s) uploaded`,
          error: '',
          fileName: '',
        };
        this.showToast(
          isAr
            ? `تم رفع ${uploadedUrls.length} صورة بنجاح`
            : `${uploadedUrls.length} image(s) uploaded`
        );
        this.$nextTick(() => lucide.createIcons());
      } catch (e) {
        this.pendingProductUploads = [];
        const msg = e?.message || (isAr ? 'تعذر رفع صور المنتج' : 'Product image upload failed');
        this.uploadState = { active: false, slot: 'product-images', bucket: 'product-images', percent: 0, message: '', error: msg, fileName: '' };
        this.showToast(msg, 'error');
      } finally {
        event.target.value = '';
      }
    },

    setMainProductImage(url) {
      this.productForm.thumbnail = url;
    },

    removeProductImage(idx) {
      const imgs = [...(this.productForm.images || [])];
      const [removed] = imgs.splice(idx, 1);
      this.productForm.images = imgs;
      if (this.productForm.thumbnail === removed) {
        this.productForm.thumbnail = imgs[0] || '';
      }
      if (removed) {
        for (const col of this.productColors) {
          if (Array.isArray(col.images)) {
            col.images = col.images.filter((u) => u !== removed);
          }
        }
      }
    },

    addProductImageUrl() {
      const url = (this.customImageUrl || '').trim();
      if (!url) return;
      const existing = Array.isArray(this.productForm.images) ? this.productForm.images : [];
      if (!existing.includes(url)) {
        this.productForm.images = [...existing, url];
      }
      if (!this.productForm.thumbnail) {
        this.productForm.thumbnail = url;
      }
      this.customImageUrl = '';
      this.showImageUrlInput = false;
    },

    async saveProduct() {
      this.productFormError = '';
      const resolvedName = (this.productForm.name_ar || this.productForm.name_en || this.productForm.name || '').trim();
      if (!resolvedName) {
        this.productFormError = this.lang === 'ar' ? 'يرجى إدخال اسم المنتج بالعربية أو الإنجليزية' : 'Please enter product name';
        this.showToast(this.productFormError, 'error');
        return;
      }

      const priceNum = Number(this.productForm.price);
      if (!Number.isFinite(priceNum) || priceNum < 0) {
        this.productFormError = this.lang === 'ar' ? 'يرجى إدخال السعر الأساسي بشكل صحيح' : 'Please enter a valid price';
        this.showToast(this.productFormError, 'error');
        return;
      }

      const hasSale = this.productForm.sale_price !== '' && this.productForm.sale_price !== null && this.productForm.sale_price !== undefined;
      const saleNum = hasSale ? Number(this.productForm.sale_price) : null;
      if (saleNum !== null) {
        if (!Number.isFinite(saleNum) || saleNum < 0) {
          this.productFormError = this.lang === 'ar' ? 'سعر العرض غير صالح' : 'Invalid sale price';
          this.showToast(this.productFormError, 'error');
          return;
        }
        if (saleNum >= priceNum) {
          this.productFormError = this.lang === 'ar' ? 'سعر العرض يجب أن يكون أقل من السعر الأساسي' : 'Sale price must be less than base price';
          this.showToast(this.productFormError, 'error');
          return;
        }
      }

      const attrs = {};
      for (const row of this.productAttrRows) {
        const cleanKey = this._cleanAttrToken(row.key);
        if (!cleanKey) continue;
        const vals = this._splitAttrValues(row.val);
        if (!vals.length) continue;
        if (this._isColorAttrKey(cleanKey)) {
          for (const cname of vals) {
            if (!this.hasProductColor(cname)) {
              this.productColors.push({ name: cname, hex: this._guessColorHex(cname), images: [] });
            }
          }
        } else {
          attrs[cleanKey] = vals.length > 1 ? vals : vals[0];
        }
      }

      const colorMedia = {};
      if (this.productColors.length) {
        const colorNames = [];
        for (const c of this.productColors) {
          const cname = this._cleanAttrToken(c.name);
          if (!cname || colorNames.includes(cname)) continue;
          colorNames.push(cname);
          colorMedia[cname] = {
            hex: c.hex || this._guessColorHex(cname),
            images: Array.isArray(c.images) ? c.images.filter((u) => typeof u === 'string' && u.length > 1) : [],
          };
        }
        if (colorNames.length) {
          attrs['اللون'] = colorNames;
        }
      }

      const cleanImages = Array.isArray(this.productForm.images)
        ? this.productForm.images.filter((u) => typeof u === 'string' && u.length > 1)
        : [];
      const cleanThumb = this.productForm.thumbnail || cleanImages[0] || null;
      const payload = {
        ...this.productForm,
        thumbnail: cleanThumb,
        images: cleanImages,
        name: resolvedName,
        sale_price: saleNum,
        price: priceNum,
        cost_price: Number(this.productForm.cost_price || 0),
        stock: Number(this.productForm.stock || 0),
        low_stock_threshold: Number(this.productForm.low_stock_threshold || 10),
        category_id: this.productForm.category_id || null,
        brand_id: this.productForm.brand_id || null,
        supplier_id: this.productForm.supplier_id || null,
        is_yemeni: Boolean(this.productForm.is_yemeni),
        attributes: attrs,
        color_media: colorMedia,
      };
      const isEdit = Boolean(this.productForm.id);
      this.savingProduct = true;
      try {
        const res = await this.api(isEdit ? `/api/products/${this.productForm.id}` : '/api/products', {
          method: isEdit ? 'PUT' : 'POST',
          body: JSON.stringify(payload),
        });
        this.productForm.id = res.data.id;
        this.showProductModal = false;
        this.showToast(this.lang === 'ar' ? 'تم حفظ المنتج بنجاح' : 'Product saved');
        await Promise.all([
          this.loadProducts(),
          this.loadSuppliers().catch(() => {}),
          this.activeTab === 'supplier_products' && this.selectedSupplierForItemsId
            ? this.selectSupplierForItems(this.selectedSupplierForItemsId).catch(() => {})
            : Promise.resolve(),
        ]);
      } catch (e) {
        this.productFormError = e?.message || (this.lang === 'ar' ? 'تعذر حفظ المنتج' : 'Failed to save product');
        this.showToast(this.productFormError, 'error');
      } finally {
        this.savingProduct = false;
      }
    },

    async addVariation() {
      if (!this.productForm.id) return;
      let parsedAttrs = {};
      const rawJson = String(this.variationForm.attrText || '').trim();
      if (rawJson) {
        try { parsedAttrs = JSON.parse(rawJson); } catch {
          this.showToast(this.lang === 'ar' ? 'صيغة JSON لسمات المتغير غير صحيحة' : 'Invalid JSON attributes', 'error');
          return;
        }
      } else {
        if (this.variationForm.color) parsedAttrs['اللون'] = this.variationForm.color;
        if (this.variationForm.size) parsedAttrs['المقاس'] = this.variationForm.size.trim();
      }
      if (!Object.keys(parsedAttrs).length) {
        this.showToast(this.lang === 'ar' ? 'اختر لوناً أو مقاساً للمتغير أولاً' : 'Select a color or size for variation', 'warning');
        return;
      }
      let resolvedVarImage = this.variationForm.image_url || null;
      if (!resolvedVarImage && parsedAttrs['اللون']) {
        const matchColor = this.productColors.find((c) => c.name === parsedAttrs['اللون']);
        if (matchColor?.images?.length) resolvedVarImage = matchColor.images[0];
      }
      await this.api(`/api/products/${this.productForm.id}/variations`, {
        method: 'POST',
        body: JSON.stringify({
          sku: this.variationForm.sku || null,
          price: Number(this.variationForm.price || this.productForm.price || 0),
          sale_price: this.variationForm.sale_price ? Number(this.variationForm.sale_price) : null,
          stock: Number(this.variationForm.stock || 0),
          image_url: resolvedVarImage,
          attributes: parsedAttrs,
        }),
      });
      const detail = await this.api(`/api/products/${this.productForm.id}`);
      this.productVariations = detail.variations;
      this.productForm.stock = detail.data.stock;
      this.variationForm = { ...this.variationForm, size: '', attrText: '' };
      this.showToast(this.lang === 'ar' ? 'تمت إضافة المتغير ومزامنة المخزون' : 'Variation added');
    },

    async deleteVariation(varId) {
      await this.api(`/api/variations/${varId}`, { method: 'DELETE' });
      const detail = await this.api(`/api/products/${this.productForm.id}`);
      this.productVariations = detail.variations;
      this.productForm.stock = detail.data.stock;
    },

    async deleteProduct(prod) {
      const name = prod.name_ar || prod.name;
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف المنتج' : 'Delete Product',
        message: this.lang === 'ar' ? `هل أنت متأكد من حذف "${name}"؟ لا يمكن التراجع عن هذا الإجراء.` : `Are you sure you want to delete "${name}"?`,
        onConfirm: async () => {
          await this.api(`/api/products/${prod.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف المنتج' : 'Product deleted');
          await this.loadProducts();
        },
      });
    },

    async loadMovements(page = this.movementsPagination.page) {
      const res = await this.api(`/api/inventory/movements?page=${page}&page_size=25`);
      this.movements = res.data;
      this.movementsPagination = res.pagination;
    },

    async submitInventoryAdjust() {
      await this.api('/api/inventory/adjust', {
        method: 'POST',
        body: JSON.stringify({
          product_id: this.adjustForm.product_id,
          variation_id: this.adjustForm.variation_id || null,
          change_qty: Number(this.adjustForm.change_qty),
          reason: this.adjustForm.reason,
          notes: this.adjustForm.notes,
        }),
      });
      this.adjustForm.notes = '';
      this.showToast(this.lang === 'ar' ? 'تم تعديل المخزون وتسجيل الحركة' : 'Inventory adjusted');
      await Promise.all([this.loadMovements(), this.loadProducts()]);
    },

    // ==================== 5. CATEGORIES & BRANDS ====================
    async loadCategoriesAndBrands() {
      const [cRes, bRes] = await Promise.all([this.api('/api/categories'), this.api('/api/brands')]);
      this.categories = cRes.data;
      this.categoryTree = cRes.tree || [];
      this.brands = bRes.data;
    },

    openCategoryModal(cat = null) {
      this.showCategoryUrlInput = false;
      this.categoryForm = cat ? { ...cat } : { name: '', name_ar: '', name_en: '', slug: '', description: '', image_url: '', parent_id: '', sort_order: 0, is_active: true };
      this.showCategoryModal = true;
    },

    async saveCategory() {
      if (this.uploadState.active && this.uploadState.slot === 'category-images') {
        this.showToast(this.lang === 'ar' ? 'يرجى الانتظار حتى يكتمل رفع الصورة' : 'Wait for upload to complete', 'warning');
        return;
      }
      const f = this.categoryForm;
      const isEdit = Boolean(f.id);
      await this.api(isEdit ? `/api/categories/${f.id}` : '/api/categories', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify({ ...f, name: f.name || f.name_ar || f.name_en, parent_id: f.parent_id || null }),
      });
      this.showCategoryModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ التصنيف' : 'Category saved');
      await this.loadCategoriesAndBrands();
    },

    async deleteCategory(cat) {
      const name = cat.name_ar || cat.name;
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف التصنيف' : 'Delete Category',
        message: this.lang === 'ar' ? `هل تريد حذف التصنيف "${name}"؟` : `Delete category "${name}"?`,
        onConfirm: async () => {
          await this.api(`/api/categories/${cat.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف التصنيف' : 'Category deleted');
          await this.loadCategoriesAndBrands();
        },
      });
    },

    hierarchicalCategories(searchQuery = '') {
      const flat = [];
      const visited = new Set();
      const visit = (nodes, depth = 0, parentLabel = '') => {
        for (const node of nodes || []) {
          if (!node || !node.id || visited.has(node.id)) continue;
          visited.add(node.id);
          const label = this.lang === 'ar'
            ? (node.name_ar || node.name || node.name_en || '')
            : (node.name_en || node.name || node.name_ar || '');
          flat.push({ ...node, _depth: depth, _parentLabel: parentLabel, _label: label });
          if (Array.isArray(node.children) && node.children.length) {
            visit(node.children, depth + 1, label);
          }
        }
      };
      if (Array.isArray(this.categoryTree) && this.categoryTree.length) {
        visit(this.categoryTree, 0, '');
      }
      for (const c of this.categories || []) {
        if (c && c.id && !visited.has(c.id)) {
          visited.add(c.id);
          const label = this.lang === 'ar'
            ? (c.name_ar || c.name || c.name_en || '')
            : (c.name_en || c.name || c.name_ar || '');
          flat.push({ ...c, _depth: c.parent_id ? 1 : 0, _parentLabel: '', _label: label });
        }
      }
      const q = String(searchQuery || '').trim().toLowerCase();
      if (!q) return flat;
      return flat.filter((c) => {
        const hay = `${c.name_ar || ''} ${c.name_en || ''} ${c.name || ''} ${c._parentLabel || ''}`.toLowerCase();
        return hay.includes(q);
      });
    },

    categoryLabelById(catId) {
      const cat = (this.categories || []).find((c) => c.id === catId);
      if (!cat) return '';
      return this.lang === 'ar'
        ? (cat.name_ar || cat.name || cat.name_en || '')
        : (cat.name_en || cat.name || cat.name_ar || '');
    },

    brandMatchesCategory(brandCatIds, targetCatId) {
      const linked = new Set((brandCatIds || []).filter(Boolean).map(String));
      const target = String(targetCatId || '').trim();
      if (!linked.size || !target) return false;
      if (linked.has(target)) return true;

      const parentOf = new Map();
      const childrenOf = new Map();
      for (const c of this.categories || []) {
        if (!c || !c.id) continue;
        const cid = String(c.id);
        const pid = c.parent_id ? String(c.parent_id) : null;
        parentOf.set(cid, pid);
        if (pid) {
          if (!childrenOf.has(pid)) childrenOf.set(pid, []);
          childrenOf.get(pid).push(cid);
        }
      }

      const descendants = (rootId) => {
        const desc = new Set();
        const stack = [...(childrenOf.get(rootId) || [])];
        while (stack.length) {
          const curr = stack.pop();
          if (desc.has(curr) || curr === rootId) continue;
          desc.add(curr);
          const kids = childrenOf.get(curr) || [];
          for (const k of kids) stack.push(k);
        }
        return desc;
      };

      for (const d of descendants(target)) {
        if (linked.has(d)) return true;
      }

      const visited = new Set([target]);
      let ancestor = parentOf.get(target);
      while (ancestor && !visited.has(ancestor)) {
        visited.add(ancestor);
        if (linked.has(ancestor)) {
          let narrowedToChild = false;
          for (const d of descendants(ancestor)) {
            if (linked.has(d)) {
              narrowedToChild = true;
              break;
            }
          }
          if (!narrowedToChild) return true;
        }
        ancestor = parentOf.get(ancestor);
      }
      return false;
    },

    unlinkedBrandsCount() {
      return (this.brands || []).filter((b) => !(b.category_ids && b.category_ids.length)).length;
    },

    filteredBrands() {
      const q = String(this.brandsSearch || '').trim().toLowerCase();
      const catFilter = String(this.brandsFilterCategoryId || '').trim();
      return (this.brands || []).filter((b) => {
        if (q) {
          const hay = `${b.name_ar || ''} ${b.name_en || ''} ${b.name || ''}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (catFilter === 'unlinked') {
          return !(b.category_ids && b.category_ids.length);
        }
        if (catFilter) {
          return this.brandMatchesCategory(b.category_ids || [], catFilter);
        }
        return true;
      });
    },

    isBrandCategorySelected(catId) {
      return Array.isArray(this.brandForm?.category_ids) && this.brandForm.category_ids.includes(catId);
    },

    toggleBrandCategory(catId) {
      const current = Array.isArray(this.brandForm?.category_ids) ? [...this.brandForm.category_ids] : [];
      const idx = current.indexOf(catId);
      if (idx >= 0) current.splice(idx, 1);
      else current.push(catId);
      this.brandForm = { ...this.brandForm, category_ids: current };
    },

    clearBrandCategories() {
      this.brandForm = { ...this.brandForm, category_ids: [] };
    },

    openBrandModal(b = null) {
      this.showBrandUrlInput = false;
      this.brandCategorySearch = '';
      if (b) {
        this.brandForm = {
          ...b,
          is_active: b.is_active !== false,
          category_ids: Array.isArray(b.category_ids) ? [...b.category_ids] : [],
        };
      } else {
        const preselected = (this.brandsFilterCategoryId && this.brandsFilterCategoryId !== 'unlinked')
          ? [this.brandsFilterCategoryId]
          : [];
        this.brandForm = {
          name: '',
          name_ar: '',
          name_en: '',
          slug: '',
          description: '',
          logo_url: '',
          is_featured: false,
          is_active: true,
          category_ids: preselected,
        };
      }
      this.showBrandModal = true;
    },

    async saveBrand() {
      if (this.uploadState.active && this.uploadState.slot === 'brand-logos') {
        this.showToast(this.lang === 'ar' ? 'يرجى الانتظار حتى يكتمل رفع الشعار' : 'Wait for upload to complete', 'warning');
        return;
      }
      const f = this.brandForm;
      const resolvedName = (f.name_ar || f.name_en || f.name || '').trim();
      if (!resolvedName) {
        this.showToast(this.lang === 'ar' ? 'يرجى إدخال اسم العلامة التجارية' : 'Please enter the brand name', 'error');
        return;
      }
      const isEdit = Boolean(f.id);
      const payload = {
        name: (f.name || f.name_en || f.name_ar || '').trim(),
        name_ar: (f.name_ar || '').trim() || null,
        name_en: (f.name_en || '').trim() || null,
        slug: (f.slug || '').trim() || null,
        description: (f.description || '').trim() || null,
        logo_url: (f.logo_url || '').trim() || null,
        is_featured: Boolean(f.is_featured),
        is_active: f.is_active !== false,
        category_ids: Array.isArray(f.category_ids) ? [...f.category_ids] : [],
      };
      await this.api(isEdit ? `/api/brands/${f.id}` : '/api/brands', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify(payload),
      });
      this.showBrandModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ الماركة' : 'Brand saved');
      await this.loadCategoriesAndBrands();
    },

    async deleteBrand(b) {
      const name = b.name_ar || b.name;
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف العلامة التجارية' : 'Delete Brand',
        message: this.lang === 'ar' ? `هل تريد حذف الماركة "${name}"؟` : `Delete brand "${name}"?`,
        onConfirm: async () => {
          await this.api(`/api/brands/${b.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف الماركة' : 'Brand deleted');
          await this.loadCategoriesAndBrands();
        },
      });
    },

    // ==================== 5B. SUPPLIERS ====================
    selectedProductSupplier() {
      const sid = this.productForm?.supplier_id;
      if (!sid) return null;
      return (this.suppliers || []).find((s) => s.id === sid) || null;
    },

    supplierWhatsAppUrl(phone) {
      let digits = String(phone || '').replace(/[^\d]/g, '');
      if (digits.startsWith('00')) digits = digits.slice(2);
      if (digits.length === 9 && digits.startsWith('7')) digits = `967${digits}`;
      return digits ? `https://wa.me/${digits}` : '#';
    },

    async loadSuppliers() {
      const qs = this.suppliersSearch && this.suppliersSearch.trim()
        ? `?search=${encodeURIComponent(this.suppliersSearch.trim())}`
        : '';
      const res = await this.api(`/api/suppliers${qs}`);
      this.suppliers = res.data || [];
    },

    openSupplierModal(sup = null, fromProduct = false) {
      this.supplierModalFromProduct = Boolean(fromProduct);
      this.supplierFormError = '';
      this.savingSupplier = false;
      this.supplierForm = sup
        ? { ...sup }
        : { name: '', phone: '', store_name: '', store_address: '', notes: '', is_active: true };
      this.showSupplierModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    async saveSupplier() {
      this.supplierFormError = '';
      const name = String(this.supplierForm.name || '').trim();
      const phone = String(this.supplierForm.phone || '').trim();
      const storeName = String(this.supplierForm.store_name || '').trim();
      const storeAddress = String(this.supplierForm.store_address || '').trim();
      const notes = String(this.supplierForm.notes || '').trim() || null;

      if (!name) {
        this.supplierFormError = this.lang === 'ar' ? 'يرجى إدخال اسم المورد' : 'Please enter supplier name';
        this.showToast(this.supplierFormError, 'error');
        return;
      }
      if (!phone) {
        this.supplierFormError = this.lang === 'ar' ? 'يرجى إدخال رقم المورد' : 'Please enter supplier phone';
        this.showToast(this.supplierFormError, 'error');
        return;
      }
      if (!storeName) {
        this.supplierFormError = this.lang === 'ar' ? 'يرجى إدخال اسم المحل (المتجر)' : 'Please enter store name';
        this.showToast(this.supplierFormError, 'error');
        return;
      }
      if (!storeAddress) {
        this.supplierFormError = this.lang === 'ar' ? 'يرجى إدخال عنوان المحل (المتجر)' : 'Please enter store address';
        this.showToast(this.supplierFormError, 'error');
        return;
      }

      const isEdit = Boolean(this.supplierForm.id);
      this.savingSupplier = true;
      try {
        const res = await this.api(isEdit ? `/api/suppliers/${this.supplierForm.id}` : '/api/suppliers', {
          method: isEdit ? 'PUT' : 'POST',
          body: JSON.stringify({
            name,
            phone,
            store_name: storeName,
            store_address: storeAddress,
            notes,
            is_active: Boolean(this.supplierForm.is_active ?? true),
          }),
        });
        this.showSupplierModal = false;
        this.suppliersSearch = '';
        await this.loadSuppliers();
        if (this.supplierModalFromProduct && res?.data?.id) {
          this.productForm.supplier_id = res.data.id;
        }
        if (isEdit && this.products.length) {
          this.loadProducts().catch(() => {});
        }
        this.showToast(this.lang === 'ar' ? 'تم حفظ بيانات المورد بنجاح' : 'Supplier saved');
      } catch (e) {
        this.supplierFormError = e?.message || (this.lang === 'ar' ? 'تعذر حفظ بيانات المورد' : 'Failed to save supplier');
        this.showToast(this.supplierFormError, 'error');
      } finally {
        this.savingSupplier = false;
      }
    },

    async deleteSupplier(sup) {
      const label = sup.store_name ? `${sup.name} (${sup.store_name})` : sup.name;
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف المورد' : 'Delete Supplier',
        message: this.lang === 'ar'
          ? `هل تريد حذف المورد "${label}"؟ ستبقى المنتجات المرتبطة به محفوظة بدون مورد.`
          : `Delete supplier "${label}"? Linked products will remain saved without a supplier.`,
        onConfirm: async () => {
          await this.api(`/api/suppliers/${sup.id}`, { method: 'DELETE' });
          if (this.selectedSupplierForItemsId === sup.id) {
            this.selectedSupplierForItemsId = '';
            this.selectedSupplierForItems = null;
            this.supplierItemsProducts = [];
          }
          this.showToast(this.lang === 'ar' ? 'تم حذف المورد' : 'Supplier deleted');
          await Promise.all([this.loadSuppliers(), this.products.length ? this.loadProducts() : Promise.resolve()]);
        },
      });
    },

    async filterProductsBySupplier(supplierId) {
      this.productsFilter = {
        search: '',
        category_id: '',
        brand_id: '',
        supplier_id: supplierId || '',
        stock_status: 'all',
        is_yemeni: '',
      };
      this.productsPagination.page = 1;
      await this.setActiveTab('products');
    },

    // ==================== 5C. SUPPLIERS & ITEMS (الموردين والأصناف) ====================
    filteredSuppliersForItems() {
      const q = String(this.supplierItemsSearch || '').trim().toLowerCase();
      if (!q) return this.suppliers || [];
      return (this.suppliers || []).filter((s) => {
        const hay = `${s.name || ''} ${s.phone || ''} ${s.store_name || ''} ${s.store_address || ''}`.toLowerCase();
        return hay.includes(q);
      });
    },

    async loadSupplierProductsTab() {
      const res = await this.api('/api/suppliers');
      this.suppliers = res.data || [];
      const matches = this.filteredSuppliersForItems();
      if (this.selectedSupplierForItemsId && matches.some((s) => s.id === this.selectedSupplierForItemsId)) {
        await this.selectSupplierForItems(this.selectedSupplierForItemsId);
      } else if (matches.length > 0) {
        await this.selectSupplierForItems(matches[0].id);
      } else {
        this.selectedSupplierForItemsId = '';
        this.selectedSupplierForItems = null;
        this.supplierItemsProducts = [];
      }
    },

    async searchSupplierForItems() {
      if (!this.suppliers.length) {
        try {
          const res = await this.api('/api/suppliers');
          this.suppliers = res.data || [];
        } catch (_) {}
      }
      const matches = this.filteredSuppliersForItems();
      if (!matches.length) {
        this.selectedSupplierForItemsId = '';
        this.selectedSupplierForItems = null;
        this.supplierItemsProducts = [];
        return;
      }
      if (!matches.some((s) => s.id === this.selectedSupplierForItemsId)) {
        await this.selectSupplierForItems(matches[0].id);
      }
    },

    async selectSupplierForItems(supplierId) {
      if (!supplierId) {
        this.selectedSupplierForItemsId = '';
        this.selectedSupplierForItems = null;
        this.supplierItemsProducts = [];
        return;
      }
      this.selectedSupplierForItemsId = supplierId;
      this.loadingSupplierItems = true;
      try {
        const qs = this.supplierItemFilter && this.supplierItemFilter.trim()
          ? `?search=${encodeURIComponent(this.supplierItemFilter.trim())}`
          : '';
        const res = await this.api(`/api/suppliers/${supplierId}${qs}`);
        this.selectedSupplierForItems = res.data || null;
        this.supplierItemsProducts = res.products || [];
      } finally {
        this.loadingSupplierItems = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async openProductModalForSupplier(supplier) {
      await this.openProductModal(null);
      if (supplier && supplier.id) {
        this.productForm.supplier_id = supplier.id;
      }
    },

    openSupplierItemDetail(prod) {
      if (!prod) return;
      this.openProductDetailView({
        ...prod,
        product_id: prod.id,
        product_name: prod.name_ar || prod.name,
        product_thumbnail: prod.thumbnail,
      });
    },

    // ==================== 6. SHIPPING ZONES & VARIABLE DELIVERY SPLIT ====================
    async loadShippingZones() {
      const qs = this.zonesSearch ? `?search=${encodeURIComponent(this.zonesSearch)}` : '';
      const res = await this.api(`/api/shipping/zones${qs}`);
      this.shippingZones = res.data;
      if (!this.zonesSearch) {
        this.allActiveShippingZones = (res.data || []).filter((z) => z && z.is_active !== false);
      }
      if (res.default_split) {
        this.deliverySplitPolicy = { ...res.default_split };
      }
    },

    async saveDeliverySplitPolicy() {
      const pct = Number(this.deliverySplitPolicy?.driver_share_percent);
      if (!Number.isFinite(pct) || pct < 0 || pct > 100) {
        this.showToast(this.lang === 'ar' ? 'نسبة الموصل يجب أن تكون بين 0% و 100%' : 'Driver % must be 0-100', 'error');
        return;
      }
      this.savingDeliverySplit = true;
      try {
        const res = await this.api('/api/drivers/pricing-split', {
          method: 'PUT',
          body: JSON.stringify({ driver_share_percent: pct }),
        });
        if (res?.data) {
          this.deliverySplitPolicy = {
            driver_share_percent: Number(res.data.driver_share_percent),
            platform_share_percent: Number(res.data.platform_share_percent),
          };
        }
        this.showToast(this.lang === 'ar' ? 'تم تحديث سياسة تقسيم رسوم التوصيل بنجاح' : 'Delivery split updated');
        if (this.activeTab === 'shipping') await this.loadShippingZones();
        if (this.activeTab === 'drivers') await this.loadDrivers();
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingDeliverySplit = false;
      }
    },

    zoneSplitPreview() {
      const fee = Math.max(0, Number(this.zoneForm?.shipping_fee || 0));
      const mode = this.zoneForm?.driver_share_type || 'percentage';
      const rawVal = this.zoneForm?.driver_share_value;
      const hasCustom = rawVal !== '' && rawVal !== null && rawVal !== undefined;
      const defaultPct = Number(this.deliverySplitPolicy?.driver_share_percent ?? 80);
      if (fee <= 0) return { driverFee: 0, platformFee: 0, driverPct: defaultPct, platformPct: 100 - defaultPct };
      if (!hasCustom) {
        const drv = Math.round(fee * (defaultPct / 100) * 100) / 100;
        return { driverFee: drv, platformFee: Math.max(0, Math.round((fee - drv) * 100) / 100), driverPct: defaultPct, platformPct: Math.round((100 - defaultPct) * 100) / 100 };
      }
      const val = Math.max(0, Number(rawVal) || 0);
      if (mode === 'fixed') {
        const drv = Math.min(fee, val);
        const plat = Math.max(0, Math.round((fee - drv) * 100) / 100);
        const pct = Math.round((drv / fee) * 10000) / 100;
        return { driverFee: drv, platformFee: plat, driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
      }
      const pct = Math.min(100, val);
      const drv = Math.round(fee * (pct / 100) * 100) / 100;
      return { driverFee: drv, platformFee: Math.max(0, Math.round((fee - drv) * 100) / 100), driverPct: pct, platformPct: Math.max(0, Math.round((100 - pct) * 100) / 100) };
    },

    groupedShippingZones() {
      const map = new Map();
      for (const z of (this.shippingZones || [])) {
        const gov = z.governorate || 'أخرى';
        if (!map.has(gov)) {
          map.set(gov, { governorate: gov, zones: [], activeCount: 0 });
        }
        const entry = map.get(gov);
        entry.zones.push(z);
        if (z.is_active) entry.activeCount += 1;
      }
      return Array.from(map.values());
    },

    suggestedDistrictsFor(governorate) {
      const clean = (governorate || '').trim();
      return (window.SHANZA_I18N.YEMEN_DISTRICTS && window.SHANZA_I18N.YEMEN_DISTRICTS[clean]) || [];
    },

    openZoneModal(z = null, presetGovernorate = null) {
      if (z) {
        this.zoneForm = {
          ...z,
          district: z.district || '',
          driver_share_type: z.driver_share_type || 'percentage',
          driver_share_value: z.driver_share_value != null ? z.driver_share_value : '',
          districtsList: [],
          districtInput: '',
        };
      } else {
        const defaultGov = presetGovernorate || 'صنعاء';
        const existingForGov = (this.shippingZones || []).find((x) => x.governorate === defaultGov);
        this.zoneForm = {
          governorate: defaultGov,
          district: '',
          districtInput: '',
          districtsList: [],
          shipping_fee: existingForGov ? existingForGov.shipping_fee : 500,
          driver_share_type: existingForGov?.driver_share_type || 'percentage',
          driver_share_value: existingForGov?.driver_share_value != null ? existingForGov.driver_share_value : '',
          free_shipping_threshold: existingForGov ? existingForGov.free_shipping_threshold : 35000,
          estimated_days_min: existingForGov ? existingForGov.estimated_days_min : 1,
          estimated_days_max: existingForGov ? existingForGov.estimated_days_max : 3,
          is_active: true,
        };
      }
      this.showZoneModal = true;
    },

    addZoneDistrictTag() {
      const raw = (this.zoneForm.districtInput || '').trim();
      if (!raw) return;
      const parts = raw.split(/[,،\n]+/).map((s) => s.trim()).filter(Boolean);
      const list = Array.isArray(this.zoneForm.districtsList) ? [...this.zoneForm.districtsList] : [];
      for (const p of parts) {
        if (!list.includes(p)) list.push(p);
      }
      this.zoneForm.districtsList = list;
      this.zoneForm.districtInput = '';
    },

    removeZoneDistrictTag(idx) {
      const list = [...(this.zoneForm.districtsList || [])];
      list.splice(idx, 1);
      this.zoneForm.districtsList = list;
    },

    toggleZoneSuggestion(name) {
      const list = Array.isArray(this.zoneForm.districtsList) ? [...this.zoneForm.districtsList] : [];
      const i = list.indexOf(name);
      if (i >= 0) list.splice(i, 1);
      else list.push(name);
      this.zoneForm.districtsList = list;
    },

    addAllSuggestedDistricts() {
      const suggested = this.suggestedDistrictsFor(this.zoneForm.governorate);
      const list = Array.isArray(this.zoneForm.districtsList) ? [...this.zoneForm.districtsList] : [];
      for (const s of suggested) {
        if (!list.includes(s)) list.push(s);
      }
      this.zoneForm.districtsList = list;
    },

    async saveZone() {
      const f = this.zoneForm;
      const isEdit = Boolean(f.id);
      const freeThreshold = f.free_shipping_threshold === '' || f.free_shipping_threshold === null ? null : Number(f.free_shipping_threshold);
      const rawShareVal = f.driver_share_value;
      const driverShareValue = (rawShareVal === '' || rawShareVal === null || rawShareVal === undefined) ? null : Number(rawShareVal);
      const driverShareType = f.driver_share_type || 'percentage';
      if (isEdit) {
        await this.api(`/api/shipping/zones/${f.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            governorate: (f.governorate || '').trim(),
            district: (f.district || '').trim() || null,
            shipping_fee: Number(f.shipping_fee || 0),
            driver_share_type: driverShareType,
            driver_share_value: driverShareValue,
            free_shipping_threshold: freeThreshold,
            estimated_days_min: Number(f.estimated_days_min ?? 1),
            estimated_days_max: Number(f.estimated_days_max ?? 3),
            is_active: Boolean(f.is_active),
          }),
        });
      } else {
        this.addZoneDistrictTag();
        const districts = Array.isArray(this.zoneForm.districtsList) ? this.zoneForm.districtsList : [];
        await this.api('/api/shipping/zones/batch', {
          method: 'POST',
          body: JSON.stringify({
            governorate: (f.governorate || '').trim(),
            districts,
            shipping_fee: Number(f.shipping_fee || 0),
            driver_share_type: driverShareType,
            driver_share_value: driverShareValue,
            free_shipping_threshold: freeThreshold,
            estimated_days_min: Number(f.estimated_days_min ?? 1),
            estimated_days_max: Number(f.estimated_days_max ?? 3),
            is_active: Boolean(f.is_active),
          }),
        });
      }
      this.showZoneModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ منطقة الشحن وتسعير التوصيل' : 'Shipping zone saved');
      await this.loadShippingZones();
    },

    // ==================== 6B. DELIVERY DRIVERS, CASH BOX & SETTLEMENTS ====================
    vehicleTypeLabel(code) {
      const entry = window.SHANZA_I18N?.VEHICLE_TYPES?.[code];
      if (!entry) return code || '—';
      return this.lang === 'ar' ? entry.ar : entry.en;
    },

    driverCommissionLabel(drv) {
      if (!drv) return '—';
      if (drv.commission_mode === 'percentage' && drv.commission_value != null) {
        return `${Number(drv.commission_value)}% للموصل`;
      }
      if (drv.commission_mode === 'fixed' && drv.commission_value != null) {
        return `${this.formatMoney(drv.commission_value)} ثابت/طلب`;
      }
      const defPct = Number(this.deliverySplitPolicy?.driver_share_percent ?? 80);
      return `حسب المنطقة / افتراضي (${defPct}%)`;
    },

    async loadDriversTab() {
      await Promise.all([this.loadDrivers(), this.loadDriverSettlementsHistory()]);
      this.$nextTick(() => lucide.createIcons());
    },

    async loadDrivers() {
      const params = new URLSearchParams();
      if (this.driversSearch?.trim()) params.set('search', this.driversSearch.trim());
      if (this.driversGovernorateFilter?.trim()) params.set('governorate', this.driversGovernorateFilter.trim());
      if (this.driversFromDate?.trim()) params.set('from_date', this.driversFromDate.trim());
      if (this.driversToDate?.trim()) params.set('to_date', this.driversToDate.trim());
      const qs = params.toString() ? `?${params.toString()}` : '';
      const res = await this.api(`/api/drivers${qs}`);
      this.drivers = res.data || [];
      this.driversSummary = res.summary || {};
      if (res.default_split) {
        this.deliverySplitPolicy = { ...res.default_split };
      }
    },

    async loadDriverSettlementsHistory() {
      const params = new URLSearchParams({ limit: '30' });
      if (this.driversFromDate?.trim()) params.set('from_date', this.driversFromDate.trim());
      if (this.driversToDate?.trim()) params.set('to_date', this.driversToDate.trim());
      const res = await this.api(`/api/drivers/settlements/history?${params.toString()}`);
      this.driverSettlementsHistory = res.data || [];
    },

    filteredCashboxDrivers() {
      const list = this.drivers || [];
      const mode = this.cashboxStatusFilter || 'all';
      const q = String(this.driversSearch || '').trim().toLowerCase();
      return list.filter((d) => {
        if (q) {
          const hay = `${d.full_name || ''} ${d.phone || ''} ${d.code || ''} ${d.governorate || ''} ${d.district || ''} ${d.vehicle_plate || ''}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (mode === 'all') return true;
        const cashRem = Number(d.cashbox_remaining ?? d.unsettled_cod_cashbox ?? 0);
        const owedRem = Number(d.owed_to_driver_remaining ?? d.unsettled_driver_earnings ?? 0);
        const anom = Boolean(d.has_overpayment_anomaly);
        if (mode === 'has_cash') return cashRem > 0;
        if (mode === 'owed') return owedRem > 0;
        if (mode === 'anomaly') return anom;
        if (mode === 'settled') return !anom && cashRem === 0 && owedRem === 0;
        return true;
      });
    },

    cashboxDriverLookupMatches() {
      const list = this.drivers || [];
      const q = String(this.cashboxDriverLookupQuery || '').trim().toLowerCase();
      if (!q) return list.slice(0, 12);
      return list.filter((d) => {
        const hay = `${d.full_name || ''} ${d.phone || ''} ${d.code || ''} ${d.governorate || ''} ${d.district || ''}`.toLowerCase();
        return hay.includes(q);
      }).slice(0, 12);
    },

    async selectCashboxDriver(drv) {
      if (!drv || !drv.id) return;
      this.selectedCashboxDriverId = drv.id;
      this.cashboxDriverLookupQuery = '';
      this.cashboxDriverDropdownOpen = false;
      this.driverReportFromDate = this.driversFromDate || '';
      this.driverReportToDate = this.driversToDate || '';
      this.driverReportSettlementStatus = 'all';
      await this.fetchDriverReport(drv.id);
    },

    clearSelectedCashboxDriver() {
      this.selectedCashboxDriverId = '';
      this.cashboxDriverLookupQuery = '';
      this.cashboxDriverDropdownOpen = false;
      this.$nextTick(() => lucide.createIcons());
    },

    async submitCashboxDriverLookup() {
      const q = String(this.cashboxDriverLookupQuery || '').trim().toLowerCase();
      const matches = this.cashboxDriverLookupMatches();
      if (!matches.length) {
        this.showToast(this.lang === 'ar' ? 'لا يوجد مندوب مطابق للبحث' : 'No matching driver found', 'warning');
        return;
      }
      const exact = matches.find((d) =>
        String(d.phone || '').trim().toLowerCase() === q
        || String(d.code || '').trim().toLowerCase() === q
        || String(d.full_name || '').trim().toLowerCase() === q
      );
      await this.selectCashboxDriver(exact || matches[0]);
    },

    async openDriverCashboxPage(drv) {
      if (!drv || !drv.id) return;
      await this.setActiveTab('driver_cashboxes');
      await this.selectCashboxDriver(drv);
    },

    printSelectedDriverCashbox() {
      const sec = document.getElementById('singleDriverCashboxWorkspace');
      if (!sec || !this.activeDriverReport?.driver) {
        this.showToast('اختر مندوباً أولاً لطباعة كشف صندوقه', 'warning');
        return;
      }
      const thermalStyle = document.getElementById('thermalPagePrintStyle');
      if (thermalStyle) thermalStyle.remove();
      let reportStyle = document.getElementById('reportPagePrintStyle');
      if (!reportStyle) {
        reportStyle = document.createElement('style');
        reportStyle.id = 'reportPagePrintStyle';
        document.head.appendChild(reportStyle);
      }
      reportStyle.innerHTML = `@page { size: A4 portrait !important; margin: 10mm !important; }`;
      document.querySelectorAll('.a4-print-section-active').forEach((el) => el.classList.remove('a4-print-section-active'));
      sec.classList.add('a4-print-section-active');
      document.body.classList.add('printing-a4-report');
      const cleanup = () => {
        document.body.classList.remove('printing-a4-report');
        sec.classList.remove('a4-print-section-active');
      };
      window.addEventListener('afterprint', cleanup, { once: true });
      setTimeout(() => {
        window.print();
        setTimeout(cleanup, 1200);
      }, 120);
    },

    setDriversQuickRange(range) {
      const today = new Date();
      const fmt = (d) => d.toISOString().slice(0, 10);
      if (range === 'today') {
        const t = fmt(today);
        this.driversFromDate = t;
        this.driversToDate = t;
      } else if (range === '7d') {
        const start = new Date(today.getTime() - 6 * 86400000);
        this.driversFromDate = fmt(start);
        this.driversToDate = fmt(today);
      } else if (range === '30d') {
        const start = new Date(today.getTime() - 29 * 86400000);
        this.driversFromDate = fmt(start);
        this.driversToDate = fmt(today);
      } else {
        this.driversFromDate = '';
        this.driversToDate = '';
      }
      this.loadDriversTab();
    },

    openDriverModal(drv = null) {
      this.driverFormError = '';
      if (!this.allActiveShippingZones.length) {
        this.loadAvailableZones();
      }
      const availGovs = this.availableGovernorates();
      if (drv) {
        this.driverForm = {
          ...drv,
          commission_mode: drv.commission_mode || 'inherit',
          commission_value: drv.commission_value != null ? drv.commission_value : '',
          vehicle_type: drv.vehicle_type || 'motorcycle',
          is_active: drv.is_active !== false,
          enable_app_account: Boolean(drv.has_app_account),
          app_email: drv.account_email || '',
          app_password: '',
          app_blocked: Boolean(drv.account_blocked),
          showAppPassword: false,
        };
      } else {
        this.driverForm = {
          code: '',
          full_name: '',
          phone: '',
          national_id: '',
          vehicle_type: 'motorcycle',
          vehicle_plate: '',
          governorate: availGovs[0] || '',
          district: '',
          address: '',
          commission_mode: 'inherit',
          commission_value: '',
          notes: '',
          is_active: true,
          enable_app_account: false,
          app_email: '',
          app_password: '',
          app_blocked: false,
          showAppPassword: false,
        };
      }
      this.showDriverModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    async saveDriver() {
      const f = this.driverForm;
      this.driverFormError = '';
      if (!String(f.full_name || '').trim()) {
        this.driverFormError = 'يرجى إدخال اسم الموصل الكامل';
        return;
      }
      if (!String(f.phone || '').trim() || String(f.phone || '').trim().length < 6) {
        this.driverFormError = 'يرجى إدخال رقم هاتف صحيح للموصل';
        return;
      }
      const mode = f.commission_mode || 'inherit';
      let commVal = null;
      if (mode !== 'inherit') {
        if (f.commission_value === '' || f.commission_value === null || f.commission_value === undefined) {
          this.driverFormError = 'يرجى إدخال قيمة نسبة أو مبلغ الموصل';
          return;
        }
        commVal = Number(f.commission_value);
      }
      const wantsAppAccount = Boolean(f.enable_app_account);
      const hasExistingAcc = Boolean(f.has_app_account);
      const rawAppPw = String(f.app_password || '');
      const cleanNid = String(f.national_id || '').replace(/[\s\-]/g, '');
      if (wantsAppAccount && !hasExistingAcc && !rawAppPw && cleanNid.length < 4) {
        this.driverFormError = 'يرجى إدخال رقم الهوية (ليُستخدم ككلمة مرور افتراضية) أو كتابة كلمة مرور لا تقل عن 6 أحرف';
        return;
      }
      if (wantsAppAccount && rawAppPw && rawAppPw.length < 6) {
        this.driverFormError = 'كلمة مرور حساب تطبيق الكابتن يجب أن لا تقل عن 6 أحرف';
        return;
      }
      this.savingDriver = true;
      try {
        const isEdit = Boolean(f.id);
        const savedRes = await this.api(isEdit ? `/api/drivers/${f.id}` : '/api/drivers', {
          method: isEdit ? 'PUT' : 'POST',
          body: JSON.stringify({
            code: (f.code || '').trim() || null,
            full_name: String(f.full_name || '').trim(),
            phone: String(f.phone || '').trim(),
            national_id: (f.national_id || '').trim() || null,
            vehicle_type: f.vehicle_type || 'motorcycle',
            vehicle_plate: (f.vehicle_plate || '').trim() || null,
            governorate: (f.governorate || '').trim() || null,
            district: (f.district || '').trim() || null,
            address: (f.address || '').trim() || null,
            commission_mode: mode,
            commission_value: commVal,
            notes: (f.notes || '').trim() || null,
            is_active: f.is_active !== false,
          }),
        });
        const savedData = (savedRes && savedRes.data) || {};
        const savedDriverId = savedData.id || f.id;
        let accountWarning = savedData.app_account_error || '';
        const nowHasAcc = hasExistingAcc || Boolean(savedData.has_app_account);
        if (savedDriverId && wantsAppAccount && !savedData.app_account_auto_created) {
          const emailChanged = String(f.app_email || '').trim().toLowerCase() !== String(f.account_email || '').trim().toLowerCase();
          const phoneChanged = String(f.phone || '').trim() !== String(f.account_phone || '').trim();
          const blockedChanged = Boolean(f.app_blocked) !== Boolean(f.account_blocked);
          const shouldSyncAccount = !nowHasAcc || rawAppPw.length > 0 || emailChanged || phoneChanged || blockedChanged;
          if (shouldSyncAccount) {
            const accBody = {
              phone: String(f.phone || '').trim(),
              email: String(f.app_email || '').trim() || null,
              is_blocked: Boolean(f.app_blocked),
            };
            if (rawAppPw) {
              accBody.password = rawAppPw;
            } else if (!nowHasAcc) {
              accBody.use_national_id_as_password = true;
            }
            await this.api(`/api/drivers/${savedDriverId}/account`, {
              method: 'POST',
              body: JSON.stringify(accBody),
            });
            accountWarning = '';
          }
        }
        this.showDriverModal = false;
        if (accountWarning) {
          this.showToast(`تم حفظ بيانات الموصل، ولكن تعذر تفعيل الحساب تلقائياً: ${accountWarning}`, 'error');
        } else {
          this.showToast(
            this.lang === 'ar'
              ? ((wantsAppAccount || savedData.app_account_auto_created)
                ? 'تم حفظ بيانات الموصل وتفعيل حساب التطبيق بنجاح (كلمة المرور الافتراضية: رقم الهوية)'
                : 'تم حفظ بيانات الموصل بنجاح')
              : 'Driver saved'
          );
        }
        await this.loadDrivers();
      } catch (e) {
        this.driverFormError = e.message || 'تعذر حفظ بيانات الموصل';
      } finally {
        this.savingDriver = false;
      }
    },

    openDriverBlockModal(drv) {
      if (!drv || !drv.id) return;
      this.driverBlockError = '';
      this.driverBlockForm = {
        driver_id: drv.id,
        full_name: drv.full_name || '',
        code: drv.code || '',
        is_blocked: Boolean(drv.is_blocked),
        reason: drv.blocked_reason || '',
      };
      this.showDriverBlockModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    async submitDriverBlock() {
      const f = this.driverBlockForm;
      if (!f || !f.driver_id) return;
      const targetBlocked = !f.is_blocked;
      this.driverBlockError = '';
      this.savingDriverBlock = true;
      try {
        await this.api(`/api/drivers/${f.driver_id}/block`, {
          method: 'POST',
          body: JSON.stringify({
            is_blocked: targetBlocked,
            reason: targetBlocked ? ((f.reason || '').trim() || null) : null,
          }),
        });
        this.showDriverBlockModal = false;
        this.showToast(
          targetBlocked
            ? 'تم حظر الكابتن وإنهاء جلساته النشطة بنجاح'
            : 'تم فك الحظر عن الكابتن وإعادة تفعيله بنجاح'
        );
        await this.loadDrivers();
      } catch (e) {
        this.driverBlockError = e.message || 'تعذر تحديث حالة حظر الكابتن';
      } finally {
        this.savingDriverBlock = false;
      }
    },

    async deleteDriver(drv) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف موصل الطلبات' : 'Delete Driver',
        message: this.lang === 'ar' ? `هل تريد حذف الموصل "${drv.full_name}"؟` : `Delete driver "${drv.full_name}"?`,
        onConfirm: async () => {
          await this.api(`/api/drivers/${drv.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف الموصل' : 'Driver deleted');
          await this.loadDrivers();
        },
      });
    },

    openDriverAccountModal(drv) {
      if (!drv || !drv.id) return;
      this.driverAccountError = '';
      this.driverAccountShowPassword = false;
      this.driverAccountForm = {
        driver_id: drv.id,
        full_name: drv.full_name || '',
        code: drv.code || '',
        national_id: drv.national_id || '',
        has_app_account: Boolean(drv.has_app_account),
        must_change_password: Boolean(drv.must_change_password),
        phone: drv.account_phone || drv.phone || '',
        email: drv.account_email || '',
        password: '',
        is_blocked: Boolean(drv.account_blocked),
      };
      this.showDriverAccountModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    async resetDriverPasswordToNationalId() {
      const f = this.driverAccountForm;
      if (!f || !f.driver_id) return;
      this.driverAccountError = '';
      this.savingDriverAccount = true;
      try {
        await this.api(`/api/drivers/${f.driver_id}/account`, {
          method: 'POST',
          body: JSON.stringify({
            phone: (f.phone || '').trim() || null,
            email: (f.email || '').trim() || null,
            use_national_id_as_password: true,
            is_blocked: false,
          }),
        });
        this.showDriverAccountModal = false;
        this.showToast('تم تعيين كلمة المرور الافتراضية برقم الهوية بنجاح');
        await this.loadDrivers();
      } catch (e) {
        this.driverAccountError = e.message || 'تعذر إعادة تعيين كلمة المرور برقم الهوية';
      } finally {
        this.savingDriverAccount = false;
      }
    },

    async saveDriverAccount() {
      const f = this.driverAccountForm;
      this.driverAccountError = '';
      const cleanNid = String(f.national_id || '').replace(/[\s\-]/g, '');
      if (!f.has_app_account && !f.password && cleanNid.length < 4) {
        this.driverAccountError = 'يرجى إدخال رقم الهوية للكابتن أو كتابة كلمة مرور لا تقل عن 6 أحرف';
        return;
      }
      if (f.password && String(f.password).length < 6) {
        this.driverAccountError = 'كلمة المرور يجب أن لا تقل عن 6 أحرف';
        return;
      }
      this.savingDriverAccount = true;
      try {
        const body = {
          phone: (f.phone || '').trim() || null,
          email: (f.email || '').trim() || null,
          is_blocked: Boolean(f.is_blocked),
        };
        if (f.password) {
          body.password = String(f.password);
        } else if (!f.has_app_account) {
          body.use_national_id_as_password = true;
        }
        await this.api(`/api/drivers/${f.driver_id}/account`, {
          method: 'POST',
          body: JSON.stringify(body),
        });
        this.showDriverAccountModal = false;
        this.showToast(
          f.has_app_account
            ? 'تم تحديث بيانات حساب تطبيق الكابتن بنجاح'
            : 'تم تفعيل حساب تطبيق الكابتن (كلمة المرور الافتراضية: رقم الهوية)'
        );
        await this.loadDrivers();
      } catch (e) {
        this.driverAccountError = e.message || 'تعذر حفظ حساب تطبيق الكابتن';
      } finally {
        this.savingDriverAccount = false;
      }
    },

    async openDriverReport(drv) {
      if (!drv || !drv.id) return;
      this.driverReportFromDate = this.driversFromDate || '';
      this.driverReportToDate = this.driversToDate || '';
      this.driverReportSettlementStatus = 'all';
      this.showDriverReportModal = true;
      await this.fetchDriverReport(drv.id);
    },

    async fetchDriverReport(driverId) {
      this.driverReportLoading = true;
      try {
        const params = new URLSearchParams();
        if (this.driverReportFromDate) params.set('from_date', this.driverReportFromDate);
        if (this.driverReportToDate) params.set('to_date', this.driverReportToDate);
        if (this.driverReportSettlementStatus) params.set('settlement_status', this.driverReportSettlementStatus);
        const res = await this.api(`/api/drivers/${driverId}/report?${params.toString()}`);
        this.activeDriverReport = res;
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.driverReportLoading = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    filteredPaymentDrivers() {
      const q = String(this.paymentsDriversSearch || '').trim().toLowerCase();
      const list = this.drivers || [];
      if (!q) return list;
      return list.filter((d) => {
        const hay = `${d.full_name || ''} ${d.phone || ''} ${d.code || ''} ${d.governorate || ''} ${d.district || ''}`.toLowerCase();
        return hay.includes(q);
      });
    },

    cashboxTxTypeLabel(txType) {
      const map = {
        driver_remittance: this.lang === 'ar' ? 'تسديد كاش من الكابتن للإدارة' : 'Cash Remittance (Driver -> Admin)',
        admin_payout: this.lang === 'ar' ? 'صرف مستحقات من الإدارة للكابتن' : 'Earnings Payout (Admin -> Driver)',
        settlement_net_deduct: this.lang === 'ar' ? 'تصفية صندوق (مقاصة صافية)' : 'EOD Settlement (Net Deduct)',
        settlement_gross_handover: this.lang === 'ar' ? 'تصفية صندوق (تسليم كامل الكاش)' : 'EOD Settlement (Gross Handover)',
      };
      return map[txType] || txType || '—';
    },

    async openCashboxTxModal(drv, defaultType = 'driver_remittance') {
      if (!drv || !drv.id) return;
      try {
        const res = await this.api(`/api/drivers/${drv.id}/report`);
        const cb = res.cashbox || {};
        const txType = defaultType === 'admin_payout' ? 'admin_payout' : 'driver_remittance';
        const suggested = txType === 'driver_remittance'
          ? Number(cb.cashbox_remaining || 0)
          : Number(cb.owed_to_driver_remaining || 0);
        this.cashboxTxForm = {
          driver_id: drv.id,
          driver_name: res.driver?.full_name || drv.full_name,
          driver_code: res.driver?.code || drv.code || '',
          cashbox: cb,
          tx_type: txType,
          amount: suggested > 0 ? suggested : '',
          payment_method: 'cash',
          payment_reference: '',
          tx_date: new Date().toISOString().slice(0, 10),
          notes: '',
        };
        this.showCashboxTxModal = true;
        this.$nextTick(() => lucide.createIcons());
      } catch (e) {
        this.showToast(e.message, 'error');
      }
    },

    onCashboxTxTypeChanged() {
      const cb = this.cashboxTxForm?.cashbox || {};
      const suggested = this.cashboxTxForm.tx_type === 'driver_remittance'
        ? Number(cb.cashbox_remaining || 0)
        : Number(cb.owed_to_driver_remaining || 0);
      this.cashboxTxForm.amount = suggested > 0 ? suggested : '';
    },

    async submitCashboxTx() {
      const f = this.cashboxTxForm;
      if (!f || !f.driver_id) return;
      const amt = Number(f.amount || 0);
      if (!Number.isFinite(amt) || amt <= 0) {
        this.showToast(this.lang === 'ar' ? 'يرجى إدخال مبلغ صحيح أكبر من صفر' : 'Enter a valid amount greater than 0', 'error');
        return;
      }
      const maxAllowed = f.tx_type === 'driver_remittance'
        ? Number(f.cashbox?.cashbox_remaining || 0)
        : Number(f.cashbox?.owed_to_driver_remaining || 0);
      if (maxAllowed <= 0) {
        this.showToast(
          f.tx_type === 'driver_remittance'
            ? 'صندوق الكابتن مُصفّى بالكامل (0 ر.ي) — لا يمكن تسجيل تسديد إضافي.'
            : 'لا توجد مستحقات معلّقة للكابتن (0 ر.ي) — لا يمكن صرف مبلغ بدون رصيد.',
          'error'
        );
        return;
      }
      if (amt > maxAllowed + 0.001) {
        this.showToast(`المبلغ المدخل (${this.formatMoney(amt)}) يتجاوز الرصيد المفتوح (${this.formatMoney(maxAllowed)})`, 'error');
        return;
      }
      this.savingCashboxTx = true;
      try {
        const res = await this.api(`/api/drivers/${f.driver_id}/cashbox/transactions`, {
          method: 'POST',
          body: JSON.stringify({
            tx_type: f.tx_type,
            amount: amt,
            payment_method: f.payment_method || 'cash',
            payment_reference: (f.payment_reference || '').trim() || null,
            tx_date: f.tx_date || null,
            notes: (f.notes || '').trim() || null,
          }),
        });
        this.showCashboxTxModal = false;
        const label = f.tx_type === 'driver_remittance'
          ? 'تم تسجيل تسديد الكابتن في الصندوق بنجاح'
          : 'تم تسجيل صرف مستحقات الكابتن بنجاح';
        this.showToast(`${label} • سند ${res?.data?.reference_no || ''}`);
        await Promise.all([
          this.loadDrivers(),
          this.loadDriverSettlementsHistory().catch(() => {}),
          (this.showDriverReportModal || this.selectedCashboxDriverId === f.driver_id) && this.activeDriverReport?.driver?.id === f.driver_id
            ? this.fetchDriverReport(f.driver_id)
            : Promise.resolve(),
        ]);
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingCashboxTx = false;
      }
    },

    async openSettlementModal(drv) {
      if (!drv || !drv.id) return;
      // Fetch fresh live cashbox state before settling
      const res = await this.api(`/api/drivers/${drv.id}/report?settlement_status=unsettled`);
      this.activeDriverReport = res;
      const cb = res.cashbox || {};
      const hasOpenOrders = (cb.unsettled_orders_count || 0) > 0;
      const hasOpenBalance = Number(cb.cashbox_remaining || 0) > 0 || Number(cb.owed_to_driver_remaining || 0) > 0;
      if (!hasOpenOrders && !hasOpenBalance) {
        this.showToast(this.lang === 'ar' ? 'لا توجد طلبات غير مصفّاة أو أرصدة مفتوحة في صندوق هذا الكابتن حالياً' : 'No unsettled orders or open cashbox balance', 'warning');
        return;
      }
      const mode = 'net_deduct';
      const expected = Number(cb.net_handover_to_admin || 0);
      this.settlementForm = {
        driver_id: drv.id,
        driver_name: res.driver?.full_name || drv.full_name,
        driver_code: res.driver?.code || drv.code || '',
        cashbox: cb,
        settlement_mode: mode,
        pay_driver_earnings_now: false,
        actual_cash_received: expected,
        settlement_date: new Date().toISOString().slice(0, 10),
        notes: '',
      };
      this.showSettlementModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    settlementExpectedHandover() {
      const cb = this.settlementForm?.cashbox || {};
      return this.settlementForm?.settlement_mode === 'gross_handover'
        ? Number(cb.gross_handover_to_admin || 0)
        : Number(cb.net_handover_to_admin || 0);
    },

    onSettlementModeChanged() {
      this.settlementForm.actual_cash_received = this.settlementExpectedHandover();
    },

    async submitDriverSettlement() {
      const f = this.settlementForm;
      if (!f || !f.driver_id) return;
      this.savingSettlement = true;
      try {
        const res = await this.api(`/api/drivers/${f.driver_id}/settlements`, {
          method: 'POST',
          body: JSON.stringify({
            settlement_mode: f.settlement_mode || 'net_deduct',
            pay_driver_earnings_now: Boolean(f.pay_driver_earnings_now),
            actual_cash_received: f.actual_cash_received === '' || f.actual_cash_received === null ? null : Number(f.actual_cash_received),
            settlement_date: f.settlement_date || null,
            notes: (f.notes || '').trim() || null,
          }),
        });
        this.showSettlementModal = false;
        this.showToast(`تمت تصفية الصندوق بنجاح • سند رقم ${res?.data?.reference_no || ''}`);
        await Promise.all([
          this.loadDrivers(),
          this.loadDriverSettlementsHistory().catch(() => {}),
          this.activeTab === 'payments' ? this.loadTransfers() : Promise.resolve(),
          (this.showDriverReportModal || this.selectedCashboxDriverId === f.driver_id)
            ? this.fetchDriverReport(f.driver_id)
            : Promise.resolve(),
        ]);
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.savingSettlement = false;
      }
    },

    exportDriverReportCsv() {
      const rep = this.activeDriverReport;
      if (!rep || !rep.driver) return;
      const headers = ['رقم الطلب', 'تاريخ التسليم', 'العميل', 'المحافظة', 'طريقة الدفع', 'إجمالي الطلب', 'رسوم التوصيل', 'حصة الموصل', 'حصة الإدارة', 'قيد الصندوق COD', 'حالة التصفية', 'رقم سند التصفية'];
      const rows = (rep.orders || []).map((o) => [
        o.order_number || o.id,
        o.delivered_at || '',
        o.customer_name || '',
        `${o.governorate || ''}${o.district ? ' - ' + o.district : ''}`,
        o.payment_method === 'cash' ? 'دفع عند الاستلام' : (o.payment_method || ''),
        Number(o.total || 0),
        Number(o.shipping_cost || 0),
        Number(o.driver_delivery_fee || 0),
        Number(o.platform_delivery_fee || 0),
        Number(o.cod_box_amount || 0),
        o.driver_settled ? 'مُصفّى' : 'في الصندوق',
        o.settlement_reference_no || '',
      ]);
      const csv = '\uFEFF' + [headers, ...rows].map((r) => r.map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(',')).join('\n');
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `driver-report-${rep.driver.code || rep.driver.id}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    },

    async reverseDriverCashboxTx(tx) {
      const driverId = this.activeDriverReport?.driver?.id;
      if (!driverId || !tx || tx.is_voided || tx.settlement_id) return;
      const reason = window.prompt(`سبب عكس وإلغاء حركة الصندوق (${tx.reference_no}):`, 'تصحيح تسديد/صرف زائد عن الرصيد');
      if (!reason || reason.trim().length < 3) return;
      try {
        await this.api(`/api/drivers/${driverId}/cashbox/transactions/${tx.id}/reverse`, {
          method: 'POST',
          body: JSON.stringify({ reason: reason.trim() }),
        });
        this.showToast(`تم عكس الحركة ${tx.reference_no} وتصحيح رصيد الصندوق بنجاح`);
        await Promise.all([
          this.fetchDriverReport(driverId),
          this.loadDrivers(),
          this.activeTab === 'finance' ? this.loadFinanceTab().catch(() => {}) : Promise.resolve(),
        ]);
      } catch (e) {
        this.showToast(e.message, 'error');
      }
    },

    printDriverReport() {
      if (!this.activeDriverReport?.driver) {
        this.showToast('انتظر تحميل كشف الكابتن أولاً', 'warning');
        return;
      }
      const thermalStyle = document.getElementById('thermalPagePrintStyle');
      if (thermalStyle) thermalStyle.remove();
      let reportStyle = document.getElementById('reportPagePrintStyle');
      if (!reportStyle) {
        reportStyle = document.createElement('style');
        reportStyle.id = 'reportPagePrintStyle';
        document.head.appendChild(reportStyle);
      }
      reportStyle.innerHTML = `@page { size: A4 portrait !important; margin: 10mm !important; }`;
      document.body.classList.add('printing-a4-modal');
      const cleanup = () => {
        document.body.classList.remove('printing-a4-modal');
      };
      window.addEventListener('afterprint', cleanup, { once: true });
      setTimeout(() => {
        window.print();
        setTimeout(cleanup, 1200);
      }, 220);
    },

    async toggleZoneActive(z) {
      await this.api(`/api/shipping/zones/${z.id}/toggle`, { method: 'PATCH' });
      this.showToast(z.is_active ? 'تم إيقاف المنطقة' : 'تم تفعيل المنطقة');
      await this.loadShippingZones();
    },

    async deleteZone(z) {
      const label = z.district ? `${z.governorate} - ${z.district}` : `${z.governorate} (كافة المديريات)`;
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف منطقة التوصيل' : 'Delete Shipping Zone',
        message: this.lang === 'ar' ? `هل تريد حذف "${label}"؟` : `Delete "${label}"?`,
        onConfirm: async () => {
          await this.api(`/api/shipping/zones/${z.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف المنطقة' : 'Zone deleted');
          await this.loadShippingZones();
        },
      });
    },

    async deleteGovernorate(governorate) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف المحافظة بالكامل' : 'Delete Governorate',
        message: this.lang === 'ar'
          ? `سيتم حذف محافظة "${governorate}" وجميع مديرياتها نهائياً، هل أنت متأكد؟`
          : `Delete governorate "${governorate}" and all its districts?`,
        onConfirm: async () => {
          await this.api(`/api/shipping/zones/by-governorate/${encodeURIComponent(governorate)}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف المحافظة ومديرياتها' : 'Governorate deleted');
          await this.loadShippingZones();
        },
      });
    },

    // ==================== 7. BANNERS, COUPONS & FLASH SALES ====================
    async loadBanners() {
      const res = await this.api('/api/banners');
      this.banners = res.data;
    },

    openBannerModal(b = null) {
      this.showBannerUrlInput = false;
      this.bannerModalError = '';
      this.bannerSaving = false;
      this.uploadState = { active: false, slot: '', bucket: '', percent: 0, message: '', error: '', fileName: '' };
      this.bannerForm = b ? { ...b } : { image_url: '', title: '', subtitle: '', action_type: 'none', action_url: '', sort_order: 1, is_active: true, start_date: '', end_date: '' };
      this.showBannerModal = true;
    },

    async saveBanner() {
      const isAr = this.lang === 'ar';
      if (this.uploadState.active && this.uploadState.bucket === 'banner-images') {
        const waitMsg = isAr ? 'يرجى الانتظار حتى يكتمل رفع الصورة أولاً' : 'Please wait for image upload to finish';
        this.bannerModalError = waitMsg;
        this.showToast(waitMsg, 'error');
        return;
      }
      const f = this.bannerForm;
      const cleanImageUrl = String(f.image_url || '').trim();
      if (!cleanImageUrl) {
        const missingMsg = isAr ? 'يرجى رفع صورة البانر أو إدخال رابط الصورة قبل الحفظ' : 'Please upload a banner image or enter an image URL';
        this.bannerModalError = missingMsg;
        this.showToast(missingMsg, 'error');
        return;
      }
      this.bannerModalError = '';
      this.bannerSaving = true;
      try {
        const isEdit = Boolean(f.id);
        await this.api(isEdit ? `/api/banners/${f.id}` : '/api/banners', {
          method: isEdit ? 'PUT' : 'POST',
          body: JSON.stringify({ ...f, image_url: cleanImageUrl }),
        });
        this.showBannerModal = false;
        this.showToast(isAr ? 'تم حفظ البانر بنجاح' : 'Banner saved');
        await this.loadBanners();
      } catch (e) {
        const errMsg = e?.message || (isAr ? 'تعذر حفظ البانر الإعلاني' : 'Failed to save banner');
        this.bannerModalError = errMsg;
        this.showToast(errMsg, 'error');
      } finally {
        this.bannerSaving = false;
      }
    },

    async deleteBanner(b) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف البانر الإعلاني' : 'Delete Banner',
        message: this.lang === 'ar' ? 'هل أنت متأكد من حذف هذا البانر الإعلاني؟' : 'Are you sure you want to delete this banner?',
        onConfirm: async () => {
          await this.api(`/api/banners/${b.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف البانر' : 'Banner deleted');
          await this.loadBanners();
        },
      });
    },

    async loadCoupons() {
      const res = await this.api('/api/coupons');
      this.coupons = res.data;
    },

    openCouponModal(c = null) {
      this.couponForm = c ? { ...c } : { code: '', description: '', discount_type: 'percentage', discount_value: 10, min_order_amount: 0, max_discount: null, usage_limit: 500, per_user_limit: 1, is_active: true };
      this.showCouponModal = true;
    },

    async saveCoupon() {
      const f = this.couponForm;
      const isEdit = Boolean(f.id);
      await this.api(isEdit ? `/api/coupons/${f.id}` : '/api/coupons', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify({
          ...f,
          discount_value: Number(f.discount_value),
          min_order_amount: Number(f.min_order_amount || 0),
          max_discount: f.max_discount ? Number(f.max_discount) : null,
          usage_limit: f.usage_limit ? Number(f.usage_limit) : null,
          per_user_limit: f.per_user_limit ? Number(f.per_user_limit) : null,
        }),
      });
      this.showCouponModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ الكوبون' : 'Coupon saved');
      await this.loadCoupons();
    },

    async deleteCoupon(c) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف كود الخصم' : 'Delete Coupon',
        message: this.lang === 'ar' ? `هل تريد حذف الكوبون "${c.code}"؟` : `Delete coupon "${c.code}"?`,
        onConfirm: async () => {
          await this.api(`/api/coupons/${c.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف الكوبون' : 'Coupon deleted');
          await this.loadCoupons();
        },
      });
    },

    async viewCouponUsages(c) {
      const res = await this.api(`/api/coupons/${c.id}/usages`);
      this.couponUsagesModal = { open: true, code: c.code, items: res.data };
    },

    async loadFlashSales() {
      const res = await this.api('/api/flash-sales');
      this.flashSales = res.data;
    },

    openFlashSaleModal(s = null) {
      const now = new Date();
      const end = new Date(now.getTime() + 48 * 3600 * 1000);
      this.flashSaleForm = s
        ? { ...s, starts_at: s.starts_at?.slice(0, 16), ends_at: s.ends_at?.slice(0, 16) }
        : { title: '', description: '', starts_at: now.toISOString().slice(0, 16), ends_at: end.toISOString().slice(0, 16), is_active: true };
      this.showFlashSaleModal = true;
    },

    async saveFlashSale() {
      const f = this.flashSaleForm;
      const isEdit = Boolean(f.id);
      await this.api(isEdit ? `/api/flash-sales/${f.id}` : '/api/flash-sales', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify({ ...f, starts_at: new Date(f.starts_at).toISOString(), ends_at: new Date(f.ends_at).toISOString() }),
      });
      this.showFlashSaleModal = false;
      this.showToast(this.lang === 'ar' ? 'تم حفظ حملة العرض الخاطف' : 'Flash sale saved');
      await this.loadFlashSales();
    },

    async deleteFlashSale(fs) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف حملة العرض الخاطف' : 'Delete Flash Sale',
        message: this.lang === 'ar' ? `هل تريد حذف حملة "${fs.title}"؟` : `Delete "${fs.title}"?`,
        onConfirm: async () => {
          await this.api(`/api/flash-sales/${fs.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف الحملة' : 'Flash sale deleted');
          await this.loadFlashSales();
        },
      });
    },

    async openFlashSaleItemModal(sale) {
      await this.ensureAllProductsPicker();
      const list = this.allProductsPicker.length ? this.allProductsPicker : this.products;
      this.flashSaleItemModal = { open: true, sale_id: sale.id, product_id: list[0]?.id || '', flash_price: 0, stock_limit: 20, sort_order: 1 };
    },

    async saveFlashSaleItem() {
      const m = this.flashSaleItemModal;
      await this.api(`/api/flash-sales/${m.sale_id}/items`, {
        method: 'POST',
        body: JSON.stringify({
          product_id: m.product_id,
          flash_price: Number(m.flash_price),
          stock_limit: m.stock_limit ? Number(m.stock_limit) : null,
          sort_order: Number(m.sort_order || 0),
        }),
      });
      m.open = false;
      this.showToast(this.lang === 'ar' ? 'تمت إضافة المنتج للعرض' : 'Item added to flash sale');
      await this.loadFlashSales();
    },

    async removeFlashSaleItem(saleId, itemId) {
      await this.api(`/api/flash-sales/${saleId}/items/${itemId}`, { method: 'DELETE' });
      await this.loadFlashSales();
    },

    // ==================== 8. CUSTOMERS & REVIEWS ====================
    async loadCustomers(page = this.customersPagination.page) {
      const qs = new URLSearchParams({ page, page_size: 20 });
      if (this.customersFilter.search) qs.set('search', this.customersFilter.search);
      if (this.customersFilter.is_blocked !== '') qs.set('is_blocked', this.customersFilter.is_blocked);
      const res = await this.api(`/api/customers?${qs.toString()}`);
      this.customers = res.data;
      this.customersPagination = res.pagination;
    },

    async openCustomerDetail(id) {
      this.customerResetCode = null;
      const res = await this.api(`/api/customers/${id}`);
      this.customerDetail = res.data;
      this.showCustomerModal = true;
    },

    async issueCustomerResetCode(customerId) {
      const res = await this.api(`/api/customers/${customerId}/reset-code`, { method: 'POST' });
      this.customerResetCode = res.data;
      if (navigator.clipboard && res.data?.code) {
        navigator.clipboard.writeText(res.data.code).catch(() => {});
      }
      this.showToast(
        this.lang === 'ar'
          ? `تم إصدار رمز الاستعادة (${res.data.code}) ونسخه للحافظة (صالح 15 دقيقة)`
          : `Reset code ${res.data.code} copied (valid 15 min)`
      );
    },

    customerResetWhatsAppUrl(phone, code, fullName = '') {
      let digits = String(phone || '').replace(/[^\d]/g, '');
      if (digits.startsWith('00')) digits = digits.slice(2);
      if (digits.length === 9 && digits.startsWith('7')) digits = `967${digits}`;
      if (!digits) return '#';
      const msg = this.lang === 'ar'
        ? `مرحباً ${fullName || 'عميلنا العزيز'}، رمز التحقق لاستعادة كلمة المرور في متجر SHANZA هو: ${code} (صالح لمدة 15 دقيقة).`
        : `Hello ${fullName || ''}, your SHANZA password reset OTP code is: ${code} (valid for 15 minutes).`;
      return `https://wa.me/${digits}?text=${encodeURIComponent(msg)}`;
    },

    openBlockModal(cust) {
      this.blockModal = { open: true, customer: cust, is_blocked: !cust.is_blocked, blocked_reason: cust.blocked_reason || '' };
    },

    async submitBlockCustomer() {
      const m = this.blockModal;
      await this.api(`/api/customers/${m.customer.id}/block`, {
        method: 'PUT',
        body: JSON.stringify({ is_blocked: m.is_blocked, blocked_reason: m.blocked_reason }),
      });
      m.open = false;
      this.showToast(this.lang === 'ar' ? 'تم تحديث حالة العميل' : 'Customer updated');
      await this.loadCustomers();
    },

    async loadReviews(page = this.reviewsPagination.page) {
      const qs = new URLSearchParams({ page, page_size: 20 });
      Object.entries(this.reviewsFilter).forEach(([k, v]) => { if (v !== '') qs.set(k, v); });
      const res = await this.api(`/api/reviews?${qs.toString()}`);
      this.reviews = res.data;
      this.reviewsPagination = res.pagination;
    },

    openReviewReplyModal(rev) {
      this.reviewReplyModal = { open: true, review: rev, admin_reply: rev.admin_reply || '' };
    },

    async submitReviewReply() {
      const m = this.reviewReplyModal;
      await this.api(`/api/reviews/${m.review.id}/reply`, {
        method: 'PUT',
        body: JSON.stringify({ admin_reply: m.admin_reply }),
      });
      m.open = false;
      this.showToast(this.lang === 'ar' ? 'تم نشر رد المتجر' : 'Store reply published');
      await this.loadReviews();
    },

    async toggleReviewVisibility(rev) {
      await this.api(`/api/reviews/${rev.id}/visibility`, {
        method: 'PUT',
        body: JSON.stringify({ is_hidden: !rev.is_hidden }),
      });
      await this.loadReviews();
    },

    async deleteReview(rev) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف التقييم' : 'Delete Review',
        message: this.lang === 'ar' ? 'هل تريد حذف هذا التقييم نهائياً؟' : 'Are you sure you want to delete this review?',
        onConfirm: async () => {
          await this.api(`/api/reviews/${rev.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف التقييم' : 'Review deleted');
          await this.loadReviews();
        },
      });
    },

    // ==================== 9. LIVE SUPPORT & NOTIFICATIONS ====================
    async loadCannedReplies() {
      const res = await this.api('/api/support/canned-replies');
      this.cannedReplies = res.data;
    },

    async loadConversations(silent = false) {
      const qs = new URLSearchParams();
      if (this.convFilter.status) qs.set('status', this.convFilter.status);
      if (this.convFilter.priority) qs.set('priority', this.convFilter.priority);
      if (this.convFilter.search) qs.set('search', this.convFilter.search);
      if (this.convFilter.assigned_to_me) qs.set('assigned_to_me', 'true');
      const res = await this.api(`/api/support/conversations?${qs.toString()}`);
      this.conversations = res.data;
      if (!silent && this.conversations.length && !this.activeConv) {
        await this.openConversation(this.conversations[0].id);
      }
    },

    async openConversation(convId, silent = false) {
      const res = await this.api(`/api/support/conversations/${convId}/messages`);
      this.activeConv = res.conversation;
      this.activeMessages = res.messages;
      if (!silent) {
        await this.loadConversations(true);
      }
      this.$nextTick(() => {
        const box = document.getElementById('supportMessagesBox');
        if (box) box.scrollTop = box.scrollHeight;
      });
    },

    async sendSupportReply() {
      if (!this.activeConv || !this.chatReplyText.trim()) return;
      await this.api(`/api/support/conversations/${this.activeConv.id}/messages`, {
        method: 'POST',
        body: JSON.stringify({ content: this.chatReplyText.trim(), message_type: 'text' }),
      });
      this.chatReplyText = '';
      await Promise.all([this.openConversation(this.activeConv.id), this.loadDashboard()]);
    },

    async updateConversationMeta(updates) {
      if (!this.activeConv) return;
      await this.api(`/api/support/conversations/${this.activeConv.id}`, {
        method: 'PUT',
        body: JSON.stringify(updates),
      });
      this.showToast(this.lang === 'ar' ? 'تم تحديث التذكرة' : 'Ticket updated');
      await Promise.all([this.openConversation(this.activeConv.id), this.loadConversations(true)]);
    },

    async loadCampaigns() {
      const res = await this.api('/api/notifications/campaigns');
      this.campaigns = res.data;
    },

    async sendCampaign() {
      const res = await this.api('/api/notifications/campaigns', {
        method: 'POST',
        body: JSON.stringify(this.campaignForm),
      });
      this.campaignForm = { title: '', body: '', type: 'promotion', target_audience: 'all', target_value: '' };
      if (res && res.push_configured === false) {
        this.showToast(
          this.lang === 'ar'
            ? 'تم حفظ الحملة في سجل التطبيق، لكن إشعارات Push الخارجية تتطلب ضبط FIREBASE_SERVICE_ACCOUNT_JSON في السيرفر'
            : 'Campaign saved in-app, but Push requires FIREBASE_SERVICE_ACCOUNT_JSON on server',
          'warning',
        );
      } else {
        const pushCount = Number(res?.push_sent_count ?? 0);
        this.showToast(
          this.lang === 'ar'
            ? `تم إرسال الحملة (${pushCount} جهاز مفعّل للـ Push)`
            : `Campaign sent (${pushCount} push devices reached)`,
        );
      }
      await this.loadCampaigns();
    },

    // ==================== 9B. IN-APP MESSAGING ====================
    defaultInAppForm() {
      return {
        id: null,
        campaign_name: '',
        description: '',
        layout: 'card',
        bg_color: '#FFFFFF',
        text_color: '#1E1915',
        title: '',
        body: '',
        portrait_image_url: '',
        landscape_image_url: '',
        same_landscape_image: true,
        primary_button_text: this.lang === 'ar' ? 'تسوق الآن' : 'Shop now',
        primary_button_text_color: '#654321',
        primary_button_action: '',
        secondary_button_text: this.lang === 'ar' ? 'إغلاق' : 'Dismiss',
        secondary_button_text_color: '#77716A',
        secondary_button_action: '',
        target_audience: 'all',
        target_value: '',
        trigger_event: 'on_app_open',
        frequency_limit: 'once_per_device',
        status: 'active',
        starts_at: '',
        ends_at: '',
      };
    },

    toDateTimeLocalInput(isoVal) {
      if (!isoVal) return '';
      try {
        const d = new Date(isoVal);
        if (Number.isNaN(d.getTime())) return '';
        const pad = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
      } catch {
        return '';
      }
    },

    async loadInAppMessages() {
      const qs = new URLSearchParams();
      if (this.inAppFilter.status) qs.set('status', this.inAppFilter.status);
      if (this.inAppFilter.layout) qs.set('layout', this.inAppFilter.layout);
      const q = qs.toString();
      const res = await this.api(`/api/in-app-messages${q ? `?${q}` : ''}`);
      this.inAppMessages = res.data || [];
      this.inAppSummary = res.summary || this.inAppSummary;
      this.$nextTick(() => lucide.createIcons());
    },

    openInAppComposer(msg = null, duplicate = false) {
      if (msg) {
        const defaults = this.defaultInAppForm();
        this.inAppForm = {
          ...defaults,
          ...msg,
          id: duplicate ? null : msg.id,
          campaign_name: duplicate ? `${msg.campaign_name} (نسخة)` : (msg.campaign_name || ''),
          description: msg.description || '',
          title: msg.title || '',
          body: msg.body || '',
          portrait_image_url: msg.portrait_image_url || '',
          landscape_image_url: msg.landscape_image_url || '',
          same_landscape_image: msg.same_landscape_image !== false,
          primary_button_text: msg.primary_button_text || '',
          primary_button_text_color: msg.primary_button_text_color || '#654321',
          primary_button_action: msg.primary_button_action || '',
          secondary_button_text: msg.secondary_button_text || '',
          secondary_button_text_color: msg.secondary_button_text_color || '#77716A',
          secondary_button_action: msg.secondary_button_action || '',
          target_value: msg.target_value || '',
          status: duplicate ? 'draft' : (msg.status || 'active'),
          starts_at: this.toDateTimeLocalInput(msg.starts_at),
          ends_at: this.toDateTimeLocalInput(msg.ends_at),
        };
      } else {
        this.inAppForm = this.defaultInAppForm();
      }
      this.inAppShowUrlInputs = { portrait: false, landscape: false };
      this.inAppComposerOpen = true;
      this.$nextTick(() => lucide.createIcons());
    },

    closeInAppComposer() {
      this.inAppComposerOpen = false;
      this.$nextTick(() => lucide.createIcons());
    },

    async uploadInAppImage(event, kind = 'portrait') {
      const file = event.target?.files?.[0];
      if (!file) return;
      const slotKey = kind === 'portrait' ? 'inapp-portrait' : 'inapp-landscape';
      try {
        await this._uploadSingleMedia({
          file,
          bucket: 'in-app-messages',
          slotKey,
          onUploaded: (data) => {
            if (kind === 'portrait') {
              this.inAppForm.portrait_image_url = data.url;
              if (this.inAppForm.same_landscape_image) {
                this.inAppForm.landscape_image_url = data.url;
              }
            } else {
              this.inAppForm.landscape_image_url = data.url;
            }
          },
        });
      } finally {
        event.target.value = '';
      }
    },

    effectiveLandscapeImage(msg = this.inAppForm) {
      if (!msg) return '';
      if (msg.same_landscape_image !== false) {
        return this.displayMediaUrl(msg.portrait_image_url, 'inapp-portrait') || '';
      }
      return (
        this.displayMediaUrl(msg.landscape_image_url, 'inapp-landscape')
        || this.displayMediaUrl(msg.portrait_image_url, 'inapp-portrait')
        || ''
      );
    },

    async saveInAppCampaign(overrideStatus = null) {
      if (this.uploadState.active && this.uploadState.bucket === 'in-app-messages') {
        this.showToast(this.lang === 'ar' ? 'يرجى الانتظار حتى يكتمل رفع الصورة' : 'Wait for upload to complete', 'warning');
        return;
      }
      const f = this.inAppForm;
      const payload = {
        ...f,
        status: overrideStatus || f.status || 'active',
        starts_at: f.starts_at ? new Date(f.starts_at).toISOString() : null,
        ends_at: f.ends_at ? new Date(f.ends_at).toISOString() : null,
        landscape_image_url: f.same_landscape_image ? f.portrait_image_url : f.landscape_image_url,
      };
      delete payload.id;
      const isEdit = Boolean(f.id);
      await this.api(isEdit ? `/api/in-app-messages/${f.id}` : '/api/in-app-messages', {
        method: isEdit ? 'PUT' : 'POST',
        body: JSON.stringify(payload),
      });
      this.inAppComposerOpen = false;
      this.showToast(
        this.lang === 'ar'
          ? (payload.status === 'draft' ? 'تم حفظ الحملة كمسودة' : 'تم نشر وحفظ حملة الرسالة داخل التطبيق')
          : 'In-app campaign saved'
      );
      await this.loadInAppMessages();
    },

    async toggleInAppStatus(msg, newStatus) {
      await this.api(`/api/in-app-messages/${msg.id}/status`, {
        method: 'PATCH',
        body: JSON.stringify({ status: newStatus }),
      });
      this.showToast(this.lang === 'ar' ? 'تم تحديث حالة الحملة' : 'Campaign status updated');
      await this.loadInAppMessages();
    },

    deleteInAppMessage(msg) {
      this.askConfirm({
        title: this.lang === 'ar' ? 'حذف حملة الرسائل' : 'Delete In-App Campaign',
        message: this.lang === 'ar'
          ? `سيتم حذف الحملة «${msg.campaign_name}» نهائياً.`
          : `Delete campaign "${msg.campaign_name}" permanently.`,
        onConfirm: async () => {
          await this.api(`/api/in-app-messages/${msg.id}`, { method: 'DELETE' });
          this.showToast(this.lang === 'ar' ? 'تم حذف الحملة' : 'Campaign deleted');
          await this.loadInAppMessages();
        },
      });
    },

    openInAppDeviceTest(msg = null) {
      this.inAppDeviceTestModal = {
        open: true,
        data: msg ? { ...msg } : { ...this.inAppForm },
      };
      this.$nextTick(() => lucide.createIcons());
    },

    inAppLayoutMeta(layout) {
      const map = {
        card: { ar: 'بطاقة (Card)', en: 'Card', icon: 'credit-card' },
        modal: { ar: 'نافذة منبثقة (Modal)', en: 'Modal', icon: 'square' },
        image_only: { ar: 'صورة فقط (Image only)', en: 'Image only', icon: 'image' },
        top_banner: { ar: 'شريط علوي (Top banner)', en: 'Top banner', icon: 'panel-top' },
      };
      return map[layout] || map.card;
    },

    inAppStatusMeta(status) {
      const map = {
        active: { ar: 'نشطة', en: 'Active', badge: 'ts-badge ts-badge-success' },
        draft: { ar: 'مسودة', en: 'Draft', badge: 'ts-badge ts-badge-neutral' },
        paused: { ar: 'متوقفة مؤقتاً', en: 'Paused', badge: 'ts-badge ts-badge-warning' },
        ended: { ar: 'منتهية', en: 'Ended', badge: 'ts-badge ts-badge-error' },
      };
      return map[status] || map.draft;
    },

    inAppTriggerLabel(trigger) {
      const map = {
        on_app_open: { ar: 'عند فتح التطبيق', en: 'On App Open' },
        on_home_view: { ar: 'عند عرض الرئيسية', en: 'On Home View' },
        on_add_to_cart: { ar: 'عند الإضافة للسلة', en: 'On Add to Cart' },
        on_checkout: { ar: 'عند صفحة الدفع', en: 'On Checkout' },
        on_order_placed: { ar: 'بعد إتمام الطلب', en: 'After Order Placed' },
      };
      return (map[trigger] && map[trigger][this.lang]) || trigger;
    },

    inAppAudienceLabel(msg) {
      const map = {
        all: { ar: 'جميع العملاء', en: 'All users' },
        governorate: { ar: `محافظة: ${msg.target_value || ''}`, en: `Gov: ${msg.target_value || ''}` },
        new_customers: { ar: 'العملاء الجدد', en: 'New customers' },
        vip_customers: { ar: 'كبار المشترين (VIP)', en: 'VIP customers' },
        user: { ar: 'عميل محدد', en: 'Specific user' },
      };
      return (map[msg.target_audience] && map[msg.target_audience][this.lang]) || msg.target_audience;
    },

    // ==================== 10. SETTINGS, STAFF & PER-PAGE GRANULAR RBAC ====================
    async loadSettingsTab() {
      if (this.settingsSubTab === 'staff' && !this.can('staff.read')) {
        this.settingsSubTab = this.can('settings.read') ? 'store' : (this.can('audit.read') ? 'audit' : 'system');
      } else if (this.settingsSubTab === 'audit' && !this.can('audit.read')) {
        this.settingsSubTab = this.can('staff.read') ? 'staff' : 'store';
      } else if ((this.settingsSubTab === 'store' || this.settingsSubTab === 'system') && !this.can('settings.read')) {
        this.settingsSubTab = this.can('staff.read') ? 'staff' : (this.can('audit.read') ? 'audit' : 'store');
      }

      const tasks = {
        settings: this.can('settings.read') ? this.api('/api/settings') : Promise.resolve(null),
        otpStatus: this.can('settings.read') ? this.api('/api/settings/otp-channels/status') : Promise.resolve(null),
        system: this.can('settings.read') ? this.api('/api/system/status') : Promise.resolve(null),
        r2: this.can('settings.read') ? this.api('/api/settings/r2-storage') : Promise.resolve(null),
        staff: this.can('staff.read') ? this.api('/api/staff') : Promise.resolve(null),
        audit: this.can('audit.read') ? this.api(`/api/audit-logs?page=${this.auditPagination.page}`) : Promise.resolve(null),
      };

      const [setRes, otpRes, sysRes, r2Res, staffRes, auditRes] = await Promise.allSettled([
        tasks.settings,
        tasks.otpStatus,
        tasks.system,
        tasks.r2,
        tasks.staff,
        tasks.audit,
      ]);
      if (setRes.status === 'fulfilled' && setRes.value) this.storeSettings = setRes.value.data;
      if (otpRes.status === 'fulfilled' && otpRes.value) this.otpStatus = otpRes.value.data;
      this.syncOtpFormFromSettings();
      if (sysRes.status === 'fulfilled' && sysRes.value) this.systemStatus = sysRes.value.data;
      if (r2Res.status === 'fulfilled' && r2Res.value) this.syncR2FormFromApi(r2Res.value.data);
      if (staffRes.status === 'fulfilled' && staffRes.value) {
        this.staffList = staffRes.value.data || [];
        if (Array.isArray(staffRes.value.permissions_catalog)) {
          this.permissionsCatalog = staffRes.value.permissions_catalog;
        }
        if (staffRes.value.role_defaults) {
          this.rolePermissionDefaults = staffRes.value.role_defaults;
        }
        if (staffRes.value.total_permissions) {
          this.totalPermissionsCount = Number(staffRes.value.total_permissions);
        }
      }
      if (auditRes.status === 'fulfilled' && auditRes.value) {
        this.auditLogs = auditRes.value.data;
        this.auditPagination = auditRes.value.pagination;
      }
      this.$nextTick(() => lucide.createIcons());
    },

    async openStaffUsersPage() {
      this.settingsSubTab = 'staff';
      await this.setActiveTab('settings');
    },

    async ensurePermissionsCatalogLoaded() {
      if (this.permissionsCatalog.length) return;
      try {
        const res = await this.api('/api/staff/permissions-catalog');
        this.permissionsCatalog = res.catalog || [];
        this.rolePermissionDefaults = res.role_defaults || {};
        this.totalPermissionsCount = Number(res.total_permissions || 37);
      } catch (_) {}
    },

    async openCreateStaffModal() {
      await this.ensurePermissionsCatalogLoaded();
      this.staffFormError = '';
      this.staffPermSearch = '';
      const defaultRole = 'order_operator';
      const defaultPerms = [...(this.rolePermissionDefaults[defaultRole] || [])];
      this.staffForm = {
        id: null,
        full_name: '',
        email: '',
        phone: '',
        password: '',
        new_password: '',
        role: defaultRole,
        is_blocked: false,
        blocked_reason: '',
        permissions: defaultPerms,
      };
      this.showStaffModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    async openEditStaffModal(s) {
      await this.ensurePermissionsCatalogLoaded();
      this.staffFormError = '';
      this.staffPermSearch = '';
      const eff = Array.isArray(s.effective_permissions)
        ? [...s.effective_permissions]
        : [...(this.rolePermissionDefaults[s.role] || [])];
      this.staffForm = {
        id: s.id,
        full_name: s.full_name || '',
        email: s.email || '',
        phone: s.phone || '',
        password: '',
        new_password: '',
        role: s.role || 'order_operator',
        is_blocked: Boolean(s.is_blocked),
        blocked_reason: s.blocked_reason || '',
        permissions: eff,
      };
      this.showStaffModal = true;
      this.$nextTick(() => lucide.createIcons());
    },

    onStaffRolePresetChange() {
      const role = this.staffForm.role;
      if (role === 'customer') {
        this.staffForm.permissions = [];
        return;
      }
      this.staffForm.permissions = [...(this.rolePermissionDefaults[role] || [])];
    },

    staffHasPerm(key) {
      return (this.staffForm.permissions || []).includes(key);
    },

    toggleStaffPerm(page, permKey) {
      const list = new Set(this.staffForm.permissions || []);
      if (list.has(permKey)) {
        list.delete(permKey);
        // Unchecking a page's read permission also unchecks its write/delete permissions
        if (page && permKey === page.read_key) {
          for (const p of (page.permissions || [])) {
            list.delete(p.key);
          }
        }
      } else {
        list.add(permKey);
        // Checking any write/sensitive/danger permission automatically enables the page's read permission
        if (page && page.read_key && permKey !== page.read_key) {
          list.add(page.read_key);
        }
      }
      this.staffForm.permissions = Array.from(list);
    },

    isStaffPageFullyChecked(page) {
      const perms = page?.permissions || [];
      return perms.length > 0 && perms.every((p) => this.staffHasPerm(p.key));
    },

    toggleStaffPageAll(page) {
      const list = new Set(this.staffForm.permissions || []);
      const allChecked = this.isStaffPageFullyChecked(page);
      for (const p of (page.permissions || [])) {
        if (allChecked) list.delete(p.key);
        else list.add(p.key);
      }
      this.staffForm.permissions = Array.from(list);
    },

    selectAllStaffPerms() {
      const all = [];
      for (const page of (this.permissionsCatalog || [])) {
        for (const p of (page.permissions || [])) {
          if (!all.includes(p.key)) all.push(p.key);
        }
      }
      this.staffForm.permissions = all;
    },

    selectReadOnlyStaffPerms() {
      const reads = [];
      for (const page of (this.permissionsCatalog || [])) {
        for (const p of (page.permissions || [])) {
          if (p.kind === 'read' && !reads.includes(p.key)) reads.push(p.key);
        }
      }
      this.staffForm.permissions = reads;
    },

    clearAllStaffPerms() {
      this.staffForm.permissions = [];
    },

    isStaffPermsCustomized() {
      const role = this.staffForm.role;
      const def = this.rolePermissionDefaults[role] || [];
      const cur = this.staffForm.permissions || [];
      if (def.length !== cur.length) return true;
      const setDef = new Set(def);
      return cur.some((p) => !setDef.has(p));
    },

    filteredPermissionsCatalog() {
      const q = String(this.staffPermSearch || '').trim().toLowerCase();
      const cat = this.permissionsCatalog || [];
      if (!q) return cat;
      return cat.filter((page) => {
        const pageHay = `${page.department_ar || ''} ${page.department_en || ''} ${page.title_ar || ''} ${page.title_en || ''}`.toLowerCase();
        if (pageHay.includes(q)) return true;
        return (page.permissions || []).some((p) =>
          `${p.label_ar || ''} ${p.label_en || ''} ${p.key || ''}`.toLowerCase().includes(q)
        );
      });
    },

    async saveStaffForm() {
      const f = this.staffForm;
      this.staffFormError = '';
      const isEdit = Boolean(f.id);
      if (!String(f.full_name || '').trim() || String(f.full_name || '').trim().length < 2) {
        this.staffFormError = 'يرجى إدخال الاسم الكامل للمستخدم (حرفين على الأقل)';
        return;
      }
      if (!isEdit) {
        if (!String(f.email || '').trim() || !String(f.email).includes('@')) {
          this.staffFormError = 'يرجى إدخال بريد إلكتروني صحيح';
          return;
        }
        if (!String(f.password || '').trim() || String(f.password).trim().length < 8) {
          this.staffFormError = 'كلمة المرور يجب أن تكون 8 أحرف على الأقل';
          return;
        }
      } else if (String(f.new_password || '').trim() && String(f.new_password).trim().length < 8) {
        this.staffFormError = 'كلمة المرور الجديدة يجب أن تكون 8 أحرف على الأقل';
        return;
      }
      if (f.role !== 'customer' && !(f.permissions || []).length) {
        this.staffFormError = 'يرجى تحديد صلاحية واحدة على الأقل لهذا المستخدم';
        return;
      }

      this.savingStaff = true;
      try {
        if (!isEdit) {
          await this.api('/api/staff', {
            method: 'POST',
            body: JSON.stringify({
              full_name: String(f.full_name).trim(),
              email: String(f.email).trim().toLowerCase(),
              phone: String(f.phone || '').trim() || null,
              password: String(f.password),
              role: f.role,
              custom_permissions: f.permissions || [],
            }),
          });
          this.showToast(this.lang === 'ar' ? 'تم إنشاء حساب المستخدم وصلاحياته بنجاح' : 'Staff user created');
        } else {
          await this.api(`/api/staff/${f.id}`, {
            method: 'PUT',
            body: JSON.stringify({
              full_name: String(f.full_name).trim(),
              phone: String(f.phone || '').trim() || null,
              role: f.role,
              is_blocked: Boolean(f.is_blocked),
              blocked_reason: String(f.blocked_reason || '').trim() || null,
              new_password: String(f.new_password || '').trim() || null,
              custom_permissions: f.role === 'customer' ? [] : (f.permissions || []),
            }),
          });
          this.showToast(this.lang === 'ar' ? 'تم حفظ بيانات وصلاحيات المستخدم بنجاح' : 'Staff permissions updated');
        }
        this.showStaffModal = false;
        await this.loadSettingsTab();
      } catch (e) {
        this.staffFormError = e.message || 'تعذر حفظ بيانات المستخدم';
      } finally {
        this.savingStaff = false;
      }
    },

    async createStaffAccount() {
      await this.saveStaffForm();
    },

    async saveStaffEdit() {
      await this.saveStaffForm();
    },

    syncR2FormFromApi(data) {
      if (!data) return;
      this.r2Status = data;
      this.r2Form = {
        provider: data.provider || 'cloudinary',
        enabled: data.enabled !== false,
        cloudinary_url: '',
        cloudinary_cloud_name: data.cloudinary_cloud_name || '',
        cloudinary_api_key: data.cloudinary_api_key || '',
        cloudinary_api_secret: '',
        r2_account_id: data.r2_account_id || '',
        s3_endpoint_url: data.s3_endpoint_url || '',
        s3_bucket: data.s3_bucket || 'shanza-media',
        s3_access_key_id: data.s3_access_key_id || '',
        s3_secret_access_key: '',
        s3_public_base_url: data.s3_public_base_url || '',
        s3_region: data.s3_region || 'auto',
        clear_secret: false,
      };
    },

    onS3EndpointInput() {
      const ep = String(this.r2Form.s3_endpoint_url || '').trim();
      const b2Match = ep.match(/^https?:\/\/s3\.([a-z0-9-]+)\.backblazeb2\.com/i);
      if (b2Match) {
        this.r2Form.s3_region = b2Match[1];
      }
    },

    cloudStorageLabel(storageObj = null) {
      const st = storageObj || this.systemStatus?.storage || {};
      const vendor = st.storage_vendor || '';
      if (vendor === 'backblaze_b2') return 'Backblaze B2 (10 GB)';
      if (vendor === 'cloudinary' || st.cloud_provider === 'cloudinary') return 'Cloudinary (25 GB)';
      if (vendor === 'cloudflare_r2') return 'Cloudflare R2 (10 GB)';
      if (vendor === 'supabase_s3') return 'Supabase S3';
      return 'التخزين السحابي S3';
    },

    onCloudinaryUrlInput() {
      let raw = String(this.r2Form.cloudinary_url || '').trim().replace(/^['"]|['"]$/g, '');
      if (raw.toUpperCase().startsWith('CLOUDINARY_URL=')) {
        raw = raw.slice(raw.indexOf('=') + 1).trim().replace(/^['"]|['"]$/g, '');
      }
      const match = raw.match(/^cloudinary:\/\/([^:@\s]+):([^@\s]+)@([^\s/?#]+)/i);
      if (!match) return;
      this.r2Form.cloudinary_api_key = decodeURIComponent(match[1]);
      this.r2Form.cloudinary_api_secret = decodeURIComponent(match[2]);
      this.r2Form.cloudinary_cloud_name = match[3].trim();
    },

    async saveR2Settings() {
      this.r2Busy = true;
      try {
        const f = this.r2Form;
        const provider = f.provider === 'r2' ? 'r2' : 'cloudinary';
        let bodyPayload;
        if (provider === 'cloudinary') {
          this.onCloudinaryUrlInput();
          const enteredClSecret = String(f.cloudinary_api_secret || '').trim();
          const clSecretPayload = f.clear_secret
            ? ''
            : (enteredClSecret || (this.r2Status?.has_cloudinary_secret ? '***' : ''));
          bodyPayload = {
            provider: 'cloudinary',
            enabled: Boolean(f.enabled),
            cloudinary_url: String(f.cloudinary_url || '').trim(),
            cloudinary_cloud_name: String(f.cloudinary_cloud_name || '').trim(),
            cloudinary_api_key: String(f.cloudinary_api_key || '').trim(),
            cloudinary_api_secret: clSecretPayload,
            clear_secret: Boolean(f.clear_secret),
          };
        } else {
          const enteredSecret = String(f.s3_secret_access_key || '').trim();
          const secretPayload = f.clear_secret
            ? ''
            : (enteredSecret || (this.r2Status?.has_secret_key ? '***' : ''));
          bodyPayload = {
            provider: 'r2',
            enabled: Boolean(f.enabled),
            r2_account_id: String(f.r2_account_id || '').trim(),
            s3_endpoint_url: String(f.s3_endpoint_url || '').trim(),
            s3_bucket: String(f.s3_bucket || '').trim(),
            s3_access_key_id: String(f.s3_access_key_id || '').trim(),
            s3_secret_access_key: secretPayload,
            s3_public_base_url: String(f.s3_public_base_url || '').trim(),
            s3_region: String(f.s3_region || 'auto').trim() || 'auto',
            clear_secret: Boolean(f.clear_secret),
          };
        }
        const res = await this.api('/api/settings/r2-storage', {
          method: 'PUT',
          body: JSON.stringify(bodyPayload),
        });
        const ok = Boolean(res?.probe?.reachable);
        this.showToast(res.message || (ok ? 'تم الربط بنجاح' : 'تم الحفظ'), ok ? 'success' : 'warning');
        await Promise.all([
          this.refreshSystemStatus(true),
          this.api('/api/settings/r2-storage?probe=true').then((r) => this.syncR2FormFromApi(r.data)).catch(() => {}),
        ]);
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.r2Busy = false;
      }
    },

    async startR2Migration() {
      const startCount = Number(
        this.systemStatus?.storage?.migratable_media_count
        ?? this.systemStatus?.storage?.pg_media_files_count
        ?? this.r2Status?.migratable_media_count
        ?? this.r2Status?.pg_media_files_count
        ?? 0
      );
      if (startCount <= 0) {
        this.showToast('لا توجد صور عامة مخزنة داخل قاعدة Neon تحتاج ترحيل حالياً', 'success');
        return;
      }
      const providerLabel = this.cloudStorageLabel(this.systemStatus?.storage);
      this.r2Migrate = {
        running: true,
        totalStart: startCount,
        migrated: 0,
        failed: 0,
        reclaimedMb: 0,
        remaining: startCount,
        errors: [],
      };
      try {
        let safetyLoops = 0;
        while (safetyLoops < 60) {
          safetyLoops += 1;
          const res = await this.api('/api/settings/r2-storage/migrate', {
            method: 'POST',
            body: JSON.stringify({ batch_size: 10, optimize_webp: true, prune_migrated: true }),
          });
          this.r2Migrate.migrated += Number(res.migrated || 0);
          this.r2Migrate.failed += Number(res.failed || 0);
          this.r2Migrate.reclaimedMb = Math.round((this.r2Migrate.reclaimedMb + Number(res.reclaimed_mb || 0)) * 100) / 100;
          this.r2Migrate.remaining = Number(res.remaining_in_db || 0);
          if (Array.isArray(res.errors) && res.errors.length) {
            this.r2Migrate.errors.push(...res.errors);
          }
          if (res.done || this.r2Migrate.remaining === 0 || Number(res.migrated || 0) === 0) {
            break;
          }
        }
        await Promise.all([
          this.refreshSystemStatus(false),
          this.api('/api/settings/r2-storage').then((r) => this.syncR2FormFromApi(r.data)).catch(() => {}),
        ]);
        if (this.r2Migrate.failed === 0) {
          this.showToast(`تم ترحيل ${this.r2Migrate.migrated} صورة إلى ${providerLabel} وتحرير ${this.r2Migrate.reclaimedMb} MB من Neon بنجاح!`);
        } else {
          this.showToast(`تم ترحيل ${this.r2Migrate.migrated} صورة (فشل ${this.r2Migrate.failed}) — راجع التفاصيل`, 'warning');
        }
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.r2Migrate.running = false;
      }
    },

    async refreshSystemStatus(probeR2 = false) {
      this.systemActionBusy = true;
      try {
        const res = await this.api(`/api/system/status${probeR2 ? '?probe_r2=true' : ''}`);
        this.systemStatus = res.data;
        if (probeR2) {
          const probe = res.data?.storage?.r2_probe;
          const provName = probe?.provider === 'cloudinary'
            ? 'Cloudinary (25 GB مجاني)'
            : (probe?.vendor === 'backblaze_b2' ? 'Backblaze B2 (10 GB مجاني)' : 'التخزين السحابي S3 / R2');
          if (probe?.configured && probe?.reachable) {
            this.showToast(this.lang === 'ar' ? `تم التحقق: اتصال ${provName} يعمل بنجاح` : `${provName} reachable`);
          } else if (probe?.configured) {
            this.showToast(probe?.error || (this.lang === 'ar' ? `تعذر الوصول إلى ${provName}` : `${provName} unreachable`), 'error');
          } else {
            this.showToast(
              this.lang === 'ar'
                ? 'لم يتم ربط التخزين السحابي بعد — اربط Cloudinary مجاناً (25 GB بدون بطاقة) أدناه'
                : 'Cloud media storage not configured yet',
              'warning'
            );
          }
        }
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.systemActionBusy = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async purgeStorefrontEdgeCache() {
      this.systemActionBusy = true;
      try {
        const res = await this.api('/api/cache/purge', { method: 'POST' });
        await Promise.all([
          this.refreshSystemStatus(false),
          this.activeTab === 'system_monitor' ? this.loadLiveMonitor(true) : Promise.resolve(),
        ]);
        this.showToast(
          this.lang === 'ar'
            ? `تم تحديث الكاش (الإصدار v${res.cache?.catalog_version || '1'})`
            : `Storefront cache purged (v${res.cache?.catalog_version || '1'})`
        );
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.systemActionBusy = false;
      }
    },

    startMonitorPolling() {
      clearInterval(this._monitorPollTimer);
      clearInterval(this._trackingPollTimer);
      clearInterval(this._trackingReplayTimer);
      this._trackingPollTimer = null;
      this._trackingReplayTimer = null;
      this.trackingReplayPlaying = false;
      this._monitorPollTimer = null;
      if (!this.monitorAutoRefresh) return;
      this._monitorPollTimer = setInterval(() => {
        if (this.activeTab === 'system_monitor' && this.monitorAutoRefresh && this.user && !this.monitorLoading) {
          this.loadLiveMonitor(true);
        }
      }, 5000);
    },

    toggleMonitorAutoRefresh() {
      this.monitorAutoRefresh = !this.monitorAutoRefresh;
      if (this.monitorAutoRefresh) {
        this.loadLiveMonitor(true);
        this.startMonitorPolling();
      } else {
        clearInterval(this._monitorPollTimer);
        this._monitorPollTimer = null;
      }
    },

    async loadLiveMonitor(silent = false, probeStorage = false) {
      if (!silent) this.monitorLoading = true;
      try {
        const res = await this.api(`/api/system/live-monitor${probeStorage ? '?probe_storage=true' : ''}`);
        this.liveMonitor = res.data;
        const now = new Date();
        this.monitorLastUpdated = now.toLocaleTimeString('en-GB', { hour12: false });
      } catch (e) {
        if (!silent) this.showToast(e.message, 'error');
      } finally {
        if (!silent) {
          this.monitorLoading = false;
          this.$nextTick(() => lucide.createIcons());
        }
      }
    },

    filteredMonitorRequests() {
      const list = this.liveMonitor?.live_activity?.recent_requests || [];
      if (this.monitorTrafficFilter === 'all') return list;
      return list.filter((r) => r.source === this.monitorTrafficFilter);
    },

    formatUptime(totalSec) {
      const s = Math.max(0, Number(totalSec || 0));
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      const rem = Math.floor(s % 60);
      if (this.lang === 'ar') {
        if (h > 0) return `${h}س ${m}د ${rem}ث`;
        if (m > 0) return `${m}د ${rem}ث`;
        return `${rem}ث`;
      }
      if (h > 0) return `${h}h ${m}m ${rem}s`;
      if (m > 0) return `${m}m ${rem}s`;
      return `${rem}s`;
    },

    formatShortTime(iso) {
      if (!iso) return '—';
      try {
        return new Date(iso).toLocaleTimeString('en-GB', { hour12: false });
      } catch {
        return '—';
      }
    },

    async vacuumNeonMedia() {
      this.vacuumBusy = true;
      try {
        const res = await this.api('/api/system/vacuum-media', { method: 'POST' });
        this.showToast(res.message || `تم استعادة ${res.reclaimed_mb || 0} MB من Neon بنجاح!`);
        await Promise.all([
          this.loadLiveMonitor(false),
          this.refreshSystemStatus(false).catch(() => {}),
        ]);
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.vacuumBusy = false;
      }
    },

    syncOtpFormFromSettings() {
      const hit = this.storeSettingValue('otp_channels');
      const val = (hit && typeof hit === 'object') ? hit : {};
      const st = this.otpStatus || {};
      this.otpForm.whatsapp_gateway_url = val.whatsapp_gateway_url || st.whatsapp_gateway_url || '';
      this.otpForm.default_country_code = String(val.default_country_code || st.default_country_code || '967');
      this.otpForm.whatsapp_gateway_token = '';
      this.otpForm.clear_token = false;
    },

    async refreshOtpStatus() {
      this.otpBusy = true;
      try {
        const res = await this.api('/api/settings/otp-channels/status');
        this.otpStatus = res.data;
      } catch (e) {
        this.showToast(e.message, 'error');
      } finally {
        this.otpBusy = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async saveOtpChannels(silent = false) {
      this.otpBusy = true;
      try {
        const existing = this.storeSettingValue('otp_channels');
        const nextVal = { ...(existing && typeof existing === 'object' ? existing : {}) };
        nextVal.whatsapp_gateway_url = String(this.otpForm.whatsapp_gateway_url || '').trim();
        nextVal.default_country_code = String(this.otpForm.default_country_code || '967').replace(/[^0-9]/g, '') || '967';
        const enteredToken = String(this.otpForm.whatsapp_gateway_token || '').trim();
        if (this.otpForm.clear_token) {
          nextVal.whatsapp_gateway_token = '';
        } else if (enteredToken) {
          nextVal.whatsapp_gateway_token = enteredToken;
        } else if (this.otpStatus?.has_whatsapp_gateway_token) {
          nextVal.whatsapp_gateway_token = '***';
        } else {
          nextVal.whatsapp_gateway_token = '';
        }
        await this.api('/api/settings/otp_channels', {
          method: 'PUT',
          body: JSON.stringify({
            value: nextVal,
            description: 'Free WhatsApp Web OTP gateway & fallback verification channels',
          }),
        });
        if (!silent) {
          this.showToast(this.lang === 'ar' ? 'تم حفظ إعدادات بوابة OTP المجانية' : 'OTP gateway settings saved');
        }
        await this.loadSettingsTab();
        return true;
      } catch (e) {
        this.showToast(e.message, 'error');
        return false;
      } finally {
        this.otpBusy = false;
      }
    },

    async testOtpDelivery() {
      this.otpTestResult = null;
      const saved = await this.saveOtpChannels(true);
      if (!saved) return;
      this.otpBusy = true;
      try {
        const res = await this.api('/api/settings/otp-test', {
          method: 'POST',
          body: JSON.stringify({ phone: this.otpForm.test_phone }),
        });
        this.otpTestResult = { ok: true, message: res.message || 'تم الإرسال بنجاح' };
        this.showToast(this.otpTestResult.message);
      } catch (e) {
        this.otpTestResult = { ok: false, message: e.message };
        this.showToast(e.message, 'error');
      } finally {
        this.otpBusy = false;
        this.$nextTick(() => lucide.createIcons());
      }
    },

    async saveSettingRow(setting) {
      let parsed = setting.value;
      if (typeof setting._raw === 'string') {
        try { parsed = JSON.parse(setting._raw); } catch {
          this.showToast('صيغة JSON غير صالحة', 'error');
          return;
        }
      }
      await this.api(`/api/settings/${setting.key}`, {
        method: 'PUT',
        body: JSON.stringify({ value: parsed, description: setting.description }),
      });
      this.showToast(this.lang === 'ar' ? 'تم حفظ الإعداد' : 'Setting saved');
      await this.loadSettingsTab();
    },

    async loadAuditLogs(page = this.auditPagination.page) {
      const qs = new URLSearchParams({ page, page_size: 30 });
      if (this.auditFilter.entity_type) qs.set('entity_type', this.auditFilter.entity_type);
      if (this.auditFilter.action) qs.set('action', this.auditFilter.action);
      const res = await this.api(`/api/audit-logs?${qs.toString()}`);
      this.auditLogs = res.data;
      this.auditPagination = res.pagination;
    },

    async saveOwnProfile() {
      const res = await this.api('/api/auth/me', {
        method: 'PUT',
        body: JSON.stringify(this.profileForm),
      });
      this.user.full_name = res.data.full_name;
      this.user.phone = res.data.phone;
      this.showToast(this.lang === 'ar' ? 'تم تحديث ملفك الشخصي' : 'Profile updated');
    },

    async saveOwnPassword() {
      await this.api('/api/auth/me/password', {
        method: 'PUT',
        body: JSON.stringify(this.passwordForm),
      });
      this.passwordForm = { current_password: '', new_password: '' };
      this.showProfileModal = false;
      this.showToast(this.lang === 'ar' ? 'تم تغيير كلمة المرور بنجاح' : 'Password updated');
    },

    // ==================== 7B-LIVE. REAL-TIME FLEET TRACKING ====================
    startTrackingPolling() {
      clearInterval(this._trackingPollTimer);
      this._trackingPollTimer = null;
      const sec = Number(this.trackingRefreshSec || 0);
      if (sec <= 0) return;
      this._trackingPollTimer = setInterval(() => {
        if (this.activeTab === 'driver_tracking' && this.user && !document.hidden) {
          this.loadDriverTracking(true);
        }
      }, sec * 1000);
    },

    setTrackingRefreshInterval(sec) {
      this.trackingRefreshSec = Number(sec || 0);
      if (this.activeTab === 'driver_tracking') {
        this.startTrackingPolling();
      }
      this.$nextTick(() => lucide.createIcons());
    },

    setTrackingFilter(filterKey) {
      this.trackingStateFilter = filterKey || 'all';
      this.loadDriverTracking(true);
    },

    async openDriverTrackingFor(drv) {
      if (!drv?.id) return;
      this.selectedTrackedDriverId = drv.id;
      this._trackingDidInitialFit = true;
      await this.setActiveTab('driver_tracking');
      const liveMatch = (this.trackingDrivers || []).find((x) => x.id === drv.id) || drv;
      this.$nextTick(() => {
        this.initDriverTrackingMap();
        this.selectTrackedDriver(liveMatch, true);
      });
    },

    selectedTrackedDriver() {
      if (!this.selectedTrackedDriverId) return null;
      return (this.trackingDrivers || []).find((d) => d.id === this.selectedTrackedDriverId) || null;
    },

    async loadDriverTracking(silent = false) {
      if (!silent) this.trackingLoading = true;
      try {
        const params = new URLSearchParams();
        if (this.trackingSearch?.trim()) params.set('search', this.trackingSearch.trim());
        if (this.trackingStateFilter && this.trackingStateFilter !== 'all') params.set('state', this.trackingStateFilter);
        if (this.trackingGovernorate?.trim()) params.set('governorate', this.trackingGovernorate.trim());
        const res = await this.api(`/api/drivers/tracking/live?${params.toString()}`);
        this.trackingDrivers = res.data || [];
        this.trackingSummary = res.summary || {};
        const now = new Date();
        this.trackingLastUpdated = now.toLocaleTimeString('en-GB', { hour12: false });

        if (!this.selectedTrackedDriverId && this.trackingDrivers.length) {
          const firstWithGps = this.trackingDrivers.find((d) => d.has_gps);
          if (firstWithGps) this.selectedTrackedDriverId = firstWithGps.id;
        }

        this.$nextTick(() => {
          if (this.activeTab === 'driver_tracking') {
            this.initDriverTrackingMap();
            this.syncDriverTrackingMarkers();
            if (!this._trackingDidInitialFit && this.trackingDrivers.some((d) => d.has_gps)) {
              this.fitAllTrackedDrivers();
              this._trackingDidInitialFit = true;
            }
          }
          lucide.createIcons();
        });
      } catch (e) {
        if (!silent) this.showToast(e.message, 'error');
      } finally {
        if (!silent) this.trackingLoading = false;
      }
    },

    initDriverTrackingMap() {
      const container = document.getElementById('driverTrackingMap');
      if (!container || typeof L === 'undefined') return;
      if (this._trackingMap && this._trackingMap._container === container) {
        this._trackingMap.invalidateSize();
        return;
      }
      if (this._trackingMap) {
        try { this._trackingMap.remove(); } catch (_) {}
      }
      const map = L.map(container, {
        zoomControl: true,
        attributionControl: false,
      }).setView([15.3694, 44.1910], 7);
      const tile = this._buildTileLayer(this.trackingMapLayer);
      if (tile) tile.addTo(map);
      this._trackingMap = map;
      this._trackingMapTile = tile;
      this._trackingDriverMarkers = L.layerGroup().addTo(map);
      this._trackingDestLayer = L.layerGroup().addTo(map);
      this._trackingTrailLayer = L.layerGroup().addTo(map);
      this._trackingReplayMarker = null;
    },

    setTrackingLayer(layerKey) {
      this.trackingMapLayer = layerKey || 'street';
      if (!this._trackingMap || typeof L === 'undefined') return;
      if (this._trackingMapTile) {
        try { this._trackingMap.removeLayer(this._trackingMapTile); } catch (_) {}
      }
      const nextTile = this._buildTileLayer(this.trackingMapLayer);
      if (nextTile) {
        nextTile.addTo(this._trackingMap);
        if (nextTile.bringToBack) nextTile.bringToBack();
      }
      this._trackingMapTile = nextTile;
    },

    toggleTrackingFullscreen() {
      const card = document.getElementById('driverTrackingMapCard');
      this.trackingFullscreen = !this.trackingFullscreen;
      if (card) card.classList.toggle('shanza-tracking-fullscreen', this.trackingFullscreen);
      setTimeout(() => {
        if (this._trackingMap) this._trackingMap.invalidateSize();
      }, 150);
      this.$nextTick(() => lucide.createIcons());
    },

    trackingVehicleEmoji(vt) {
      const m = { motorcycle: '🏍', car: '🚗', van: '🚐', bicycle: '🚲' };
      return m[String(vt || '').toLowerCase()] || '🚚';
    },

    trackingStateLabel(st) {
      const m = {
        live: 'مباشر الآن',
        recent: 'نشط قريباً',
        stale: 'إشارة قديمة',
        offline: 'غير متصل',
        no_gps: 'بدون GPS',
        blocked: 'محظور',
      };
      return m[st] || st || '—';
    },

    trackingStateColorHex(d) {
      if (d?.is_blocked || (d?.is_mock_location && d?.has_gps)) return '#DC2626';
      if (d?.out_for_delivery_count > 0 && (d?.tracking_state === 'live' || d?.tracking_state === 'recent')) return '#654321';
      if (d?.tracking_state === 'live') return '#10B981';
      if (d?.tracking_state === 'recent') return '#059669';
      if (d?.tracking_state === 'stale') return '#D97706';
      return '#78716C';
    },

    trackingStateColorClass(st) {
      return {
        live: 'bg-emerald-500',
        recent: 'bg-emerald-600',
        stale: 'bg-amber-500',
        blocked: 'bg-red-600',
        no_gps: 'bg-stone-500',
        offline: 'bg-stone-400',
      }[st] || 'bg-stone-500';
    },

    trackingStateBadgeClass(st) {
      return {
        live: 'bg-emerald-500/15 text-emerald-700',
        recent: 'bg-emerald-500/10 text-emerald-700',
        stale: 'bg-amber-500/15 text-amber-800',
        blocked: 'bg-red-500/15 text-red-700',
        no_gps: 'bg-stone-500/12 text-[var(--ts-text-secondary)]',
        offline: 'bg-stone-500/12 text-[var(--ts-text-secondary)]',
      }[st] || 'bg-stone-500/12 text-[var(--ts-text-secondary)]';
    },

    formatSecondsAgo(sec) {
      if (sec === null || sec === undefined) return 'بدون إشارة';
      const s = Math.max(0, Math.round(Number(sec)));
      if (s < 60) return `منذ ${s}ث`;
      const m = Math.round(s / 60);
      if (m < 60) return `منذ ${m}د`;
      const h = Math.round(m / 60);
      if (h < 24) return `منذ ${h}س`;
      const days = Math.round(h / 24);
      return `منذ ${days} يوم`;
    },

    formatTrackingTime(iso) {
      if (!iso) return '';
      try {
        return new Date(iso).toLocaleTimeString('en-GB', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
      } catch { return ''; }
    },

    _createTrackedDriverIcon(d, selected) {
      const color = this.trackingStateColorHex(d);
      const isLive = d.tracking_state === 'live' && !d.is_blocked;
      const emoji = this.trackingVehicleEmoji(d.vehicle_type);
      const safeName = this.escapeHtml((d.full_name || d.code || '').split(' ').slice(0, 2).join(' '));
      const badge = (d.active_orders_count || 0) > 0
        ? `<span class="shanza-drv-badge">${Number(d.active_orders_count)}</span>`
        : '';
      const heading = d.last_heading != null ? Number(d.last_heading) : null;
      const arrowHtml = heading !== null
        ? `<span style="position:absolute;top:-11px;left:50%;transform:translateX(-50%) rotate(${heading}deg);font-size:11px;color:${color};text-shadow:0 0 3px #fff;">▲</span>`
        : '';
      const warnIcon = d.is_mock_location ? '⚠ ' : '';
      return L.divIcon({
        className: 'bg-transparent border-0',
        iconSize: [120, 68],
        iconAnchor: [60, 24],
        popupAnchor: [0, -24],
        html: `<div class="shanza-drv-marker">
          <div class="shanza-drv-ring ${isLive ? 'shanza-drv-pulse' : ''} ${selected ? 'is-selected' : ''}"
            style="background:${color};color:${color};border:3px solid #fff;box-shadow:0 6px 16px rgba(0,0,0,0.24);">
            ${arrowHtml}
            <span style="font-size:20px;line-height:1;">${emoji}</span>
            ${badge}
          </div>
          <div class="shanza-drv-label" style="background:${selected ? '#654321' : 'rgba(255,255,255,0.96)'};color:${selected ? '#fff' : '#29251F'};">${warnIcon}${safeName}</div>
        </div>`,
      });
    },

    syncDriverTrackingMarkers() {
      if (!this._trackingMap || !this._trackingDriverMarkers || !this._trackingDestLayer) return;
      this._trackingDriverMarkers.clearLayers();
      this._trackingDestLayer.clearLayers();

      for (const d of this.trackingDrivers || []) {
        if (!d.has_gps) continue;
        const pos = [Number(d.last_lat), Number(d.last_lng)];
        const selected = this.selectedTrackedDriverId === d.id;
        const marker = L.marker(pos, {
          icon: this._createTrackedDriverIcon(d, selected),
          zIndexOffset: selected ? 900 : (d.tracking_state === 'live' ? 400 : 100),
        });
        marker.on('click', () => this.selectTrackedDriver(d, false));

        const speedTxt = d.last_speed_kmh != null ? `${Number(d.last_speed_kmh).toFixed(1)} كم/س` : '—';
        const accTxt = d.last_accuracy_m != null ? `±${Math.round(d.last_accuracy_m)} م` : '—';
        const popupHtml = `<div dir="rtl" style="font-size:11.5px;line-height:1.55;min-width:190px">
          <div style="font-weight:800;color:#29251F">${this.escapeHtml(d.full_name)} <span style="color:#654321">(${this.escapeHtml(d.code || '')})</span></div>
          <div style="color:#666">${this.escapeHtml(this.trackingStateLabel(d.tracking_state))} • ${this.escapeHtml(this.formatSecondsAgo(d.seconds_since_ping))}</div>
          <div>السرعة: <strong>${speedTxt}</strong> | الدقة: <strong>${accTxt}</strong></div>
          <div>طلبات نشطة: <strong>${d.active_orders_count || 0}</strong> | اليوم: <strong>${d.today_delivered_count || 0}</strong></div>
          ${d.is_mock_location ? '<div style="color:#DC2626;font-weight:800">⚠ تحذير: موقع GPS وهمي!</div>' : ''}
        </div>`;
        marker.bindPopup(popupHtml);
        marker.addTo(this._trackingDriverMarkers);

        if (selected && d.last_accuracy_m != null && Number(d.last_accuracy_m) > 5) {
          L.circle(pos, {
            radius: Math.min(Number(d.last_accuracy_m), 800),
            color: this.trackingStateColorHex(d),
            fillColor: this.trackingStateColorHex(d),
            fillOpacity: 0.12,
            weight: 1.2,
          }).addTo(this._trackingDriverMarkers);
        }

        // Customer destination pins & dashed lines
        if (this.trackingShowDestinations && (selected || d.out_for_delivery_count > 0)) {
          for (const ord of (d.active_orders || [])) {
            if (ord.dest_lat == null || ord.dest_lng == null) continue;
            const dest = [Number(ord.dest_lat), Number(ord.dest_lng)];
            const lineColor = ord.status === 'shipped' ? '#654321' : '#C39A45';
            L.polyline([pos, dest], {
              color: lineColor,
              weight: selected ? 3 : 2,
              dashArray: '7 7',
              opacity: selected ? 0.85 : 0.45,
            }).addTo(this._trackingDestLayer);

            const destPin = L.marker(dest, { icon: this._createShanzaPinIcon() });
            destPin.bindPopup(`<div dir="rtl" style="font-size:11px;line-height:1.5">
              <strong>${this.escapeHtml(ord.order_number)}</strong><br>
              العميل: ${this.escapeHtml(ord.customer_name || '')}<br>
              ${this.escapeHtml(ord.city || '')} ${this.escapeHtml(ord.district || '')}<br>
              ${ord.distance_km != null ? `المسافة: <strong>${ord.distance_km} كم</strong> (~${ord.eta_minutes} د)` : ''}
            </div>`);
            destPin.addTo(this._trackingDestLayer);
          }
        }
      }
    },

    async selectTrackedDriver(drv, fly = true) {
      if (!drv?.id) return;
      this.selectedTrackedDriverId = drv.id;
      this.stopTrailReplay();
      this.syncDriverTrackingMarkers();
      if (this._trackingMap && fly) {
        if (drv.has_gps) {
          this._trackingMap.flyTo([Number(drv.last_lat), Number(drv.last_lng)], Math.max(this._trackingMap.getZoom(), 15), { duration: 0.7 });
        } else if (drv.governorate) {
          const fallback = this.yemenGovernorateCenter(drv.governorate);
          this._trackingMap.flyTo(fallback, 12, { duration: 0.7 });
        }
      }
      await this.loadTrackedDriverTrail(drv.id);
      this.$nextTick(() => lucide.createIcons());
    },

    async loadTrackedDriverTrail(driverId) {
      if (!driverId) return;
      this.trackingTrailLoading = true;
      this.stopTrailReplay();
      try {
        const res = await this.api(`/api/drivers/tracking/${encodeURIComponent(driverId)}/trail?hours=${Number(this.trackingTrailHours || 12)}`);
        this.trackingTrailPoints = res.points || [];
        this.trackingTrailStops = res.stops || [];
        this.trackingTrailStats = res.stats || {};
        this.trackingReplayIndex = Math.max(0, this.trackingTrailPoints.length - 1);
        this.syncDriverTrackingTrail();
      } catch (e) {
        this.trackingTrailPoints = [];
        this.trackingTrailStops = [];
        this.trackingTrailStats = {};
      } finally {
        this.trackingTrailLoading = false;
      }
    },

    syncDriverTrackingTrail() {
      if (!this._trackingTrailLayer) return;
      this._trackingTrailLayer.clearLayers();
      this._trackingReplayMarker = null;
      if (!this.trackingShowTrail || this.trackingTrailPoints.length < 2) return;

      const latlngs = this.trackingTrailPoints.map((p) => [Number(p.latitude), Number(p.longitude)]);
      L.polyline(latlngs, {
        color: '#654321',
        weight: 5,
        opacity: 0.25,
      }).addTo(this._trackingTrailLayer);
      L.polyline(latlngs, {
        color: '#C39A45',
        weight: 3,
        opacity: 0.95,
      }).addTo(this._trackingTrailLayer);

      // Start marker (S)
      const firstPt = this.trackingTrailPoints[0];
      L.circleMarker([Number(firstPt.latitude), Number(firstPt.longitude)], {
        radius: 7,
        color: '#fff',
        fillColor: '#10B981',
        fillOpacity: 1,
        weight: 2,
      }).bindPopup(`<div dir="rtl" style="font-size:11px"><strong>بداية المسار</strong><br>${this.escapeHtml(this.formatTrackingTime(firstPt.recorded_at))}</div>`)
        .addTo(this._trackingTrailLayer);

      // Stop markers (stationary >= 3 min)
      for (const st of this.trackingTrailStops || []) {
        L.circleMarker([Number(st.latitude), Number(st.longitude)], {
          radius: 7,
          color: '#fff',
          fillColor: '#DC2626',
          fillOpacity: 0.9,
          weight: 2,
        }).bindPopup(`<div dir="rtl" style="font-size:11px"><strong>نقطة توقف</strong><br>المدة: <strong>${st.duration_minutes} دقيقة</strong><br>من: ${this.escapeHtml(this.formatTrackingTime(st.started_at))}</div>`)
          .addTo(this._trackingTrailLayer);
      }
    },

    stopTrailReplay() {
      clearInterval(this._trackingReplayTimer);
      this._trackingReplayTimer = null;
      this.trackingReplayPlaying = false;
    },

    toggleTrailReplay() {
      if (this.trackingReplayPlaying) {
        this.stopTrailReplay();
        return;
      }
      if (this.trackingTrailPoints.length < 2) return;
      if (this.trackingReplayIndex >= this.trackingTrailPoints.length - 1) {
        this.trackingReplayIndex = 0;
      }
      this.trackingReplayPlaying = true;
      this.renderReplayPoint();
      this._trackingReplayTimer = setInterval(() => {
        if (this.trackingReplayIndex >= this.trackingTrailPoints.length - 1) {
          this.stopTrailReplay();
          return;
        }
        this.trackingReplayIndex += 1;
        this.renderReplayPoint();
      }, 450);
    },

    renderReplayPoint() {
      if (!this._trackingMap || !this._trackingTrailLayer) return;
      const pt = this.trackingTrailPoints[this.trackingReplayIndex];
      if (!pt) return;
      const pos = [Number(pt.latitude), Number(pt.longitude)];
      if (!this._trackingReplayMarker) {
        this._trackingReplayMarker = L.circleMarker(pos, {
          radius: 10,
          color: '#fff',
          fillColor: '#2563EB',
          fillOpacity: 0.96,
          weight: 3,
        }).addTo(this._trackingTrailLayer);
      } else {
        this._trackingReplayMarker.setLatLng(pos);
      }
      const spd = pt.speed_kmh != null ? `${Number(pt.speed_kmh).toFixed(1)} كم/س` : '—';
      this._trackingReplayMarker.bindTooltip(`${this.formatTrackingTime(pt.recorded_at)} • ${spd}`, { direction: 'top' });
    },

    fitAllTrackedDrivers() {
      if (!this._trackingMap) return;
      const coords = (this.trackingDrivers || [])
        .filter((d) => d.has_gps)
        .map((d) => [Number(d.last_lat), Number(d.last_lng)]);
      if (!coords.length) {
        this._trackingMap.setView([15.3694, 44.1910], 7);
        return;
      }
      if (coords.length === 1) {
        this._trackingMap.flyTo(coords[0], 15, { duration: 0.6 });
        return;
      }
      this._trackingMap.fitBounds(L.latLngBounds(coords), { padding: [55, 55], maxZoom: 15 });
    },

    fitActiveTrackedDrivers() {
      if (!this._trackingMap) return;
      const coords = (this.trackingDrivers || [])
        .filter((d) => d.has_gps && (d.tracking_state === 'live' || d.tracking_state === 'recent' || d.out_for_delivery_count > 0))
        .map((d) => [Number(d.last_lat), Number(d.last_lng)]);
      if (!coords.length) {
        this.fitAllTrackedDrivers();
        return;
      }
      if (coords.length === 1) {
        this._trackingMap.flyTo(coords[0], 15, { duration: 0.6 });
        return;
      }
      this._trackingMap.fitBounds(L.latLngBounds(coords), { padding: [55, 55], maxZoom: 15 });
    },
  };
}
