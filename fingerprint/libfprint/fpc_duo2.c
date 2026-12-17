/* SPDX-License-Identifier: GPL-3.0-or-later */
/*
 * fpc_duo2: libfprint's driver for the Surface Duo 2's fingerprint reader, an
 * FPC1020-family sensor whose SPI bus belongs to TrustZone. Match on sensor:
 * capture, matching and the encrypted template database are FPC's trusted
 * application "fpcrel" in QTEE, driven by OpenDuo's fpc_tee engine (vendored
 * next to this file from the repository's fingerprint/, the same C unit as
 * the duo2-fingerprintd CLI). No template, image or score ever reaches this
 * driver: a print carries only the TA's finger id.
 *
 * The engine blocks, so every operation runs on a worker thread; its events
 * (what the finger must do) come back to fprintd's main context in order and
 * become libfprint's enroll progress, retries and results, as the table in
 * fingerprint/README.md says. The TA is loaded when fprintd opens the device
 * (Claim) and unloaded when it closes it (Release).
 *
 * The device is found through the environment (FP_DEVICE_TYPE_VIRTUAL):
 * FP_DUO2_FPC names the directory with the TA's pieces (fpcrel.mdt and
 * .b00-.b07, imported read-only from the phone's modem partition); the
 * libfprint package's drop-in for fprintd.service sets it, lets fprintd reach
 * /dev/fpc1020 and /dev/tee0 and gives it the state directory
 * /var/lib/duo2-fingerprint.
 */

#define FP_COMPONENT "fpc_duo2"

#include <errno.h>

#include "drivers_api.h"
#include "fpc_tee.h"

#define SENSOR_DEV "/dev/fpc1020"
#define STATE_DIR "/var/lib/duo2-fingerprint"
#define ENROL_TOUCH_SECONDS 120 /* the wait for each touch while enrolling */
#define IDENTIFY_SECONDS 3600   /* verify / identify: until fprintd stops it */
/* The most touches the TA takes (24: its count after the first is 23); it
 * ends sooner, as soon as the touches cover enough of the finger. Known from
 * the start, so fprintd's NumEnrollStages does not jump at the first touch;
 * a TA that says otherwise is followed. */
#define NR_ENROLL_STAGES 24
#define MAX_PRINTS 25

typedef enum {
  JOB_OPEN,
  JOB_CLOSE,
  JOB_ENROL,
  JOB_IDENTIFY,
  JOB_LIST,
  JOB_DELETE,
  JOB_CLEAR,
} FpcDuo2Job;

G_DECLARE_FINAL_TYPE (FpiDeviceFpcDuo2, fpi_device_fpc_duo2, FPI, DEVICE_FPC_DUO2, FpDevice);

struct _FpiDeviceFpcDuo2
{
  FpDevice      parent;

  fpc_tee      *tee;
  gchar        *ta_dir;
  GMainContext *ctx;      /* where libfprint runs this device */
  GThread      *thread;   /* the running job */

  /* The job: set on the main context before the thread starts, read by the
   * thread; the results the other way round, read after the join. */
  FpcDuo2Job job;
  guint32    arg_id;
  gint       result;
  guint32    result_id;   /* enrol: the new finger id; identify: the match (0: none) */
  guint32    ids[MAX_PRINTS];
  gint       n_ids;

  /* Main context only. */
  gint       stages_done; /* the enrolment touches the TA took */
  gint       last_retry;  /* the last retry event of an identify, or -1 */
  gboolean   reported;    /* the identify's match is out already */
};

G_DEFINE_TYPE (FpiDeviceFpcDuo2, fpi_device_fpc_duo2, FP_TYPE_DEVICE);

static const FpIdEntry id_table[] = {
  { .virtual_envvar = "FP_DUO2_FPC", .driver_data = 0 },
  { .virtual_envvar = NULL }
};

/* ---- the worker and its messages ---------------------------------------- */

typedef struct
{
  FpiDeviceFpcDuo2 *self;
  gboolean          done; /* the job finished, else an engine event */
  fpc_event         ev;
  gint              remaining;
  guint32           finger_id;
} Message;

static void
message_free (gpointer data)
{
  Message *m = data;

  g_object_unref (m->self);
  g_free (m);
}

static gboolean deliver (gpointer data);

/* From the worker thread to the device's main context, in order (idle
 * sources of one priority run in the order they were attached). */
static void
post (FpiDeviceFpcDuo2 *self, gboolean done, fpc_event ev, gint remaining, guint32 finger_id)
{
  Message *m = g_new0 (Message, 1);
  GSource *source = g_idle_source_new ();

  m->self = g_object_ref (self);
  m->done = done;
  m->ev = ev;
  m->remaining = remaining;
  m->finger_id = finger_id;
  g_source_set_priority (source, G_PRIORITY_DEFAULT);
  g_source_set_callback (source, deliver, m, message_free);
  g_source_attach (source, self->ctx);
  g_source_unref (source);
}

/* On the worker thread: the match's finger id is the identify job's result. */
static void
on_engine_event (void *user, fpc_event ev, int remaining, uint32_t finger_id)
{
  FpiDeviceFpcDuo2 *self = user;

  if (ev == FPC_MATCH && self->job == JOB_IDENTIFY)
    self->result_id = finger_id;
  post (self, FALSE, ev, remaining, finger_id);
}

static void
on_engine_log (const char *line)
{
  fp_dbg ("%s", line);
}

static gpointer
worker (gpointer data)
{
  FpiDeviceFpcDuo2 *self = data;
  gint r = 0;

  switch (self->job)
    {
    case JOB_OPEN:
      /* The file service is served too: the TA may keep files of its own
       * during enrolment (only in the state directory's ta-files, never
       * Android's). The engine opens the QTEE session under it once for
       * fprintd's lifetime; open and close load and unload the TA. */
      r = fpc_tee_open (&self->tee, self->ta_dir, STATE_DIR, 1);
      if (r == 0)
        fpc_tee_set_callback (self->tee, on_engine_event, self);
      break;

    case JOB_CLOSE:
      fpc_tee_close (self->tee);
      self->tee = NULL;
      break;

    case JOB_ENROL:
      r = fpc_tee_enrol (self->tee, &self->result_id, ENROL_TOUCH_SECONDS);
      break;

    case JOB_IDENTIFY:
      /* One touch: libfprint ends the action on a retry, fprintd restarts it. */
      self->result_id = 0;
      r = fpc_tee_identify (self->tee, IDENTIFY_SECONDS, 1);
      break;

    case JOB_LIST:
      r = self->n_ids = fpc_tee_list (self->tee, self->ids, MAX_PRINTS);
      break;

    case JOB_DELETE:
      r = fpc_tee_delete (self->tee, self->arg_id);
      break;

    case JOB_CLEAR:
      /* An empty database in place of whatever is stored, also one the
       * TA refuses: clearing must always be possible. */
      r = fpc_tee_clear (self->tee);
      break;
    }
  self->result = r;
  post (self, TRUE, 0, 0, 0);
  return NULL;
}

static void
start_job (FpiDeviceFpcDuo2 *self, FpcDuo2Job job)
{
  g_assert (self->thread == NULL);
  g_clear_pointer (&self->ctx, g_main_context_unref);
  self->ctx = g_main_context_ref_thread_default ();
  self->job = job;
  self->result = 0;
  self->result_id = 0;
  self->n_ids = 0;
  self->last_retry = -1;
  self->reported = FALSE;
  if (self->tee)
    fpc_tee_cancel_clear (self->tee);
  self->thread = g_thread_new ("fpc_duo2", worker, self);
}

/* ---- prints: only the TA's finger id ------------------------------------- */

static void
print_set_id (FpPrint *print, guint32 id)
{
  fpi_print_set_type (print, FPI_PRINT_RAW);
  fpi_print_set_device_stored (print, TRUE);
  g_object_set (print, "fpi-data", g_variant_new ("(u)", id), NULL);
}

static FpPrint *
print_new (FpiDeviceFpcDuo2 *self, guint32 id)
{
  FpPrint *print = fp_print_new (FP_DEVICE (self));

  print_set_id (print, id);
  return print;
}

static guint32
print_get_id (FpPrint *print)
{
  g_autoptr(GVariant) data = NULL;
  guint32 id = 0;

  g_object_get (print, "fpi-data", &data, NULL);
  if (data && g_variant_is_of_type (data, G_VARIANT_TYPE ("(u)")))
    g_variant_get (data, "(u)", &id);
  return id;
}

/* ---- events and results -------------------------------------------------- */

/* The engine's retry events as libfprint retries (fingerprint/README.md). */
static gint
retry_code (fpc_event ev)
{
  switch (ev)
    {
    case FPC_WAIT_FINGER_UP:
      return FP_DEVICE_RETRY_REMOVE_FINGER;

    case FPC_RETRY_PARTIAL:
      return FP_DEVICE_RETRY_CENTER_FINGER;

    case FPC_RETRY_TOO_FAST:
      return FP_DEVICE_RETRY_TOO_SHORT;

    case FPC_RETRY_INSUFFICIENT:
    case FPC_RETRY_IMAGER_DIRTY:
    case FPC_RETRY_TRY_AGAIN:
      return FP_DEVICE_RETRY_GENERAL;

    case FPC_CAPTURE_GOOD:
    case FPC_ENROL_PROGRESS:
    case FPC_ENROL_DONE:
    case FPC_MATCH:
    case FPC_NO_MATCH:
    case FPC_TIMEOUT:
    case FPC_ERROR_HW:
    case FPC_ERROR_NO_SPACE:
    case FPC_ERROR_AUTH_REQUIRED:
    case FPC_FINGER_NEEDED:
    case FPC_FINGER_DOWN:
    default:
      return -1;
    }
}

static void report_match (FpiDeviceFpcDuo2 *self, guint32 id);

static void
handle_event (FpiDeviceFpcDuo2 *self, fpc_event ev, gint remaining, guint32 finger_id)
{
  FpDevice *dev = FP_DEVICE (self);
  gint code = retry_code (ev);

  fp_dbg ("event %s (%d)", fpc_event_name (ev), remaining);
  /* fprintd's finger-needed / finger-present: "touch the sensor", "reading" */
  if (ev == FPC_FINGER_NEEDED)
    fpi_device_report_finger_status (dev, FP_FINGER_STATUS_NEEDED);
  else if (ev == FPC_FINGER_DOWN)
    fpi_device_report_finger_status (dev, FP_FINGER_STATUS_PRESENT);
  else if (ev != FPC_WAIT_FINGER_UP)
    fpi_device_report_finger_status (dev, FP_FINGER_STATUS_NONE);

  if (self->job == JOB_ENROL)
    {
      if (code >= 0)
        {
          fpi_device_enroll_progress (dev, self->stages_done, NULL, fpi_device_retry_new (code));
        }
      else if (ev == FPC_ENROL_PROGRESS)
        {
          gint total = self->stages_done + 1 + MAX (remaining, 0);

          /* Only a touch the TA took counts (a refused one came as a
           * retry). The TA says how many more it takes at most: the total
           * follows it (fprintd's NumEnrollStages adds the stage of its own
           * duplicate check), so it is an upper bound: the TA ends sooner
           * once it has enough, and the completion comes then. */
          self->stages_done++;
          if (total != fp_device_get_nr_enroll_stages (dev))
            fpi_device_set_nr_enroll_stages (dev, total);
          fpi_device_enroll_progress (dev, self->stages_done, NULL, NULL);
        }
    }
  else if (self->job == JOB_IDENTIFY && code >= 0 && ev != FPC_WAIT_FINGER_UP)
    {
      /* Reported with the result: a retry ends libfprint's action. The
       * finger still on the sensor is waited for silently. */
      self->last_retry = ev;
    }
  else if (self->job == JOB_IDENTIFY && (ev == FPC_MATCH || ev == FPC_NO_MATCH))
    {
      /* The answer at once: the engine still folds a matched touch into
       * the template and stores the database before the job ends, and the
       * caller need not wait for that (fprintd sends VerifyStatus now). */
      report_match (self, ev == FPC_MATCH ? finger_id : 0);
    }
}

static GError *
result_error (gint r)
{
  if (r == -ECANCELED)
    return g_error_new_literal (G_IO_ERROR, G_IO_ERROR_CANCELLED, "Cancelled");
  if (r == -ETIMEDOUT)
    return fpi_device_error_new_msg (FP_DEVICE_ERROR_GENERAL, "No finger detected. Timed out.");
  if (r == -ENOSPC)
    return fpi_device_error_new_msg (FP_DEVICE_ERROR_DATA_FULL, "No room for another fingerprint.");
  if (r == 1)
    return fpi_device_error_new_msg (FP_DEVICE_ERROR_GENERAL,
                                     "Fingerprint not saved: the enrolment was not authorised "
                                     "(no accepted gatekeeper token).");
  /* GENERAL, not PROTO: fprintd says "disconnected" for PROTO, and the
   * reader is still there; the next operation loads everything again. */
  return fpi_device_error_new_msg (FP_DEVICE_ERROR_GENERAL, "Something went wrong. Try again.");
}

static void
finish_enrol (FpiDeviceFpcDuo2 *self)
{
  FpDevice *dev = FP_DEVICE (self);
  FpPrint *print = NULL;

  if (self->result != 0)
    {
      fpi_device_enroll_complete (dev, NULL, result_error (self->result));
      return;
    }
  if (self->result_id == 0)
    {
      fpi_device_enroll_complete (dev, NULL,
                                  fpi_device_error_new_msg (FP_DEVICE_ERROR_GENERAL,
                                                            "The TA saved no new finger id"));
      return;
    }
  fpi_device_get_enroll_data (dev, &print);
  print_set_id (print, self->result_id);
  fp_info ("enrolled: finger id %u", self->result_id);
  fpi_device_enroll_complete (dev, g_object_ref (print), NULL);
}

/* A match (ID) or no match (0), reported once per action. */
static void
report_match (FpiDeviceFpcDuo2 *self, guint32 id)
{
  FpDevice *dev = FP_DEVICE (self);

  if (self->reported)
    return;
  self->reported = TRUE;
  if (fpi_device_get_current_action (dev) == FPI_DEVICE_ACTION_VERIFY)
    {
      FpPrint *print = NULL;

      fpi_device_get_verify_data (dev, &print);
      if (id && id == print_get_id (print))
        fpi_device_verify_report (dev, FPI_MATCH_SUCCESS, print_new (self, id), NULL);
      else
        fpi_device_verify_report (dev, FPI_MATCH_FAIL, NULL, NULL);
    }
  else
    {
      GPtrArray *gallery = NULL;
      FpPrint *match = NULL;
      guint i;

      fpi_device_get_identify_data (dev, &gallery);
      for (i = 0; id && gallery && i < gallery->len && !match; i++)
        if (print_get_id (g_ptr_array_index (gallery, i)) == id)
          match = g_ptr_array_index (gallery, i);
      /* A finger in the TA that is not in the gallery (another user's, or
       * left over) comes back as the device's print: fprintd's enrolment
       * check then removes a leftover. */
      fpi_device_identify_report (dev, match, id ? print_new (self, id) : NULL, NULL);
    }
}

static void
finish_identify (FpiDeviceFpcDuo2 *self)
{
  FpDevice *dev = FP_DEVICE (self);
  gboolean verify = fpi_device_get_current_action (dev) == FPI_DEVICE_ACTION_VERIFY;

  if (self->reported)
    {
      /* The answer went out at its event; a later failure (the template
       * update's store) does not change it. */
    }
  else if (self->result == -EAGAIN && self->last_retry >= 0)
    {
      GError *retry = fpi_device_retry_new (retry_code (self->last_retry));

      if (verify)
        fpi_device_verify_report (dev, FPI_MATCH_ERROR, NULL, retry);
      else
        fpi_device_identify_report (dev, NULL, NULL, retry);
    }
  else if (self->result < 0)
    {
      if (verify)
        fpi_device_verify_complete (dev, result_error (self->result));
      else
        fpi_device_identify_complete (dev, result_error (self->result));
      return;
    }
  else
    {
      report_match (self, self->result_id);
    }
  if (verify)
    fpi_device_verify_complete (dev, NULL);
  else
    fpi_device_identify_complete (dev, NULL);
}

static void
finish_list (FpiDeviceFpcDuo2 *self)
{
  GPtrArray *prints;
  gint i;

  if (self->result < 0)
    {
      fpi_device_list_complete (FP_DEVICE (self), NULL, result_error (self->result));
      return;
    }
  prints = g_ptr_array_new_with_free_func (g_object_unref);
  for (i = 0; i < self->n_ids; i++)
    g_ptr_array_add (prints, g_object_ref_sink (print_new (self, self->ids[i])));
  fpi_device_list_complete (FP_DEVICE (self), prints, NULL);
}

static void
finish_job (FpiDeviceFpcDuo2 *self)
{
  FpDevice *dev = FP_DEVICE (self);
  GError *error = NULL;

  g_thread_join (self->thread);
  self->thread = NULL;
  if (self->result < 0 && self->job != JOB_ENROL && self->job != JOB_IDENTIFY)
    error = result_error (self->result);

  switch (self->job)
    {
    case JOB_OPEN:
      fpi_device_open_complete (dev, error);
      break;

    case JOB_CLOSE:
      fpi_device_close_complete (dev, error);
      break;

    case JOB_ENROL:
      finish_enrol (self);
      break;

    case JOB_IDENTIFY:
      finish_identify (self);
      break;

    case JOB_LIST:
      g_clear_error (&error);
      finish_list (self);
      break;

    case JOB_DELETE:
      fpi_device_delete_complete (dev, error);
      break;

    case JOB_CLEAR:
      fpi_device_clear_storage_complete (dev, error);
      break;
    }
}

static gboolean
deliver (gpointer data)
{
  Message *m = data;

  if (m->done)
    finish_job (m->self);
  else
    handle_event (m->self, m->ev, m->remaining, m->finger_id);
  return G_SOURCE_REMOVE;
}

/* ---- the device class ----------------------------------------------------- */

static void
fpc_duo2_probe (FpDevice *dev)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (dev);
  const gchar *env = fpi_device_get_virtual_env (dev);

  g_autofree gchar *mdt = NULL;

  g_free (self->ta_dir);
  self->ta_dir = g_strdup (env);
  if (!g_file_test (SENSOR_DEV, G_FILE_TEST_EXISTS))
    {
      fpi_device_probe_complete (dev, NULL, NULL,
                                 fpi_device_error_new_msg (FP_DEVICE_ERROR_NOT_SUPPORTED,
                                                           "No %s: the kernel has no fpc1020_tee",
                                                           SENSOR_DEV));
      return;
    }
  /* The TA is the phone's own, imported from its modem partition: none, no
   * reader (fprintd then offers no device, and Settings no page). */
  mdt = g_build_filename (self->ta_dir, "fpcrel.mdt", NULL);
  if (!g_file_test (mdt, G_FILE_TEST_IS_REGULAR))
    {
      fpi_device_probe_complete (dev, NULL, NULL,
                                 fpi_device_error_new_msg (FP_DEVICE_ERROR_NOT_SUPPORTED,
                                                           "No %s: the TA was not imported",
                                                           mdt));
      return;
    }
  fpi_device_probe_complete (dev, "fpc1020", NULL, NULL);
}

static void
fpc_duo2_open (FpDevice *dev)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (dev);

  self->stages_done = 0;
  fpi_device_set_nr_enroll_stages (dev, NR_ENROLL_STAGES);
  start_job (self, JOB_OPEN);
}

static void
fpc_duo2_close (FpDevice *dev)
{
  start_job (FPI_DEVICE_FPC_DUO2 (dev), JOB_CLOSE);
}

static void
fpc_duo2_enroll (FpDevice *dev)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (dev);

  self->stages_done = 0;
  start_job (self, JOB_ENROL);
}

static void
fpc_duo2_identify (FpDevice *dev)
{
  start_job (FPI_DEVICE_FPC_DUO2 (dev), JOB_IDENTIFY);
}

static void
fpc_duo2_list (FpDevice *dev)
{
  start_job (FPI_DEVICE_FPC_DUO2 (dev), JOB_LIST);
}

static void
fpc_duo2_delete (FpDevice *dev)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (dev);
  FpPrint *print = NULL;

  fpi_device_get_delete_data (dev, &print);
  self->arg_id = print_get_id (print);
  if (!self->arg_id)
    {
      fpi_device_delete_complete (dev, fpi_device_error_new (FP_DEVICE_ERROR_DATA_INVALID));
      return;
    }
  start_job (self, JOB_DELETE);
}

static void
fpc_duo2_clear_storage (FpDevice *dev)
{
  start_job (FPI_DEVICE_FPC_DUO2 (dev), JOB_CLEAR);
}

static void
fpc_duo2_cancel (FpDevice *dev)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (dev);

  if (self->thread && self->tee)
    fpc_tee_cancel (self->tee);
}

static void
fpi_device_fpc_duo2_init (FpiDeviceFpcDuo2 *self)
{
  self->last_retry = -1;
}

static void
fpi_device_fpc_duo2_finalize (GObject *object)
{
  FpiDeviceFpcDuo2 *self = FPI_DEVICE_FPC_DUO2 (object);

  if (self->thread)
    {
      if (self->tee)
        fpc_tee_cancel (self->tee);
      g_thread_join (self->thread);
    }
  if (self->tee)
    fpc_tee_close (self->tee);
  g_clear_pointer (&self->ctx, g_main_context_unref);
  g_free (self->ta_dir);
  G_OBJECT_CLASS (fpi_device_fpc_duo2_parent_class)->finalize (object);
}

static void
fpi_device_fpc_duo2_class_init (FpiDeviceFpcDuo2Class *klass)
{
  FpDeviceClass *dev_class = FP_DEVICE_CLASS (klass);
  GObjectClass *object_class = G_OBJECT_CLASS (klass);

  object_class->finalize = fpi_device_fpc_duo2_finalize;

  dev_class->id = FP_COMPONENT;
  dev_class->full_name = "Surface Duo 2 fingerprint reader (FPC1020, match in TrustZone)";
  dev_class->type = FP_DEVICE_TYPE_VIRTUAL;
  dev_class->id_table = id_table;
  dev_class->scan_type = FP_SCAN_TYPE_PRESS;
  dev_class->nr_enroll_stages = NR_ENROLL_STAGES;
  dev_class->temp_hot_seconds = -1; /* a waiting sensor does not heat up */

  dev_class->probe = fpc_duo2_probe;
  dev_class->open = fpc_duo2_open;
  dev_class->close = fpc_duo2_close;
  dev_class->enroll = fpc_duo2_enroll;
  dev_class->verify = fpc_duo2_identify;
  dev_class->identify = fpc_duo2_identify;
  dev_class->list = fpc_duo2_list;
  dev_class->delete = fpc_duo2_delete;
  dev_class->clear_storage = fpc_duo2_clear_storage;
  dev_class->cancel = fpc_duo2_cancel;

  fpi_device_class_auto_initialize_features (dev_class);
  fpc_tee_set_log (on_engine_log);
}
