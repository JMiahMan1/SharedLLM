package com.jarvisos.app;

import android.content.Context;
import android.provider.MediaStore;

import androidx.annotation.NonNull;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import java.util.concurrent.TimeUnit;

/**
 * Runs {@link PhotoBackup} while the app is closed: soon after a new photo (Android wakes it when the gallery
 * changes) and every few hours as a backstop. Android itself waits for the Wi-Fi and the charger.
 */
public class PhotoBackupWorker extends Worker {
    private static final String PERIODIC = "photo_backup";
    private static final String NEW_PHOTO = "photo_backup_new_photo";
    private static final String MORE = "photo_backup_more";
    private static final int PERIOD_HOURS = 6;
    /** Android ends a worker after ten minutes; stopping before that keeps what was sent on the books. */
    private static final long BUDGET_MS = 9 * 60_000L;

    public PhotoBackupWorker(@NonNull Context context, @NonNull WorkerParameters params) {
        super(context, params);
    }

    /** Safe to call often: what is planned already stays. */
    static void schedule(Context context) {
        if (PhotoBackup.enabled(context)) plan(context, ExistingPeriodicWorkPolicy.KEEP, ExistingWorkPolicy.KEEP);
    }

    /** After the switch or another choice (Wi-Fi, charger): planned anew, and a run as soon as it is allowed. */
    static void reschedule(Context context) {
        plan(context, ExistingPeriodicWorkPolicy.UPDATE, ExistingWorkPolicy.REPLACE);
        WorkManager.getInstance(context).enqueueUniqueWork(MORE, ExistingWorkPolicy.REPLACE,
                new OneTimeWorkRequest.Builder(PhotoBackupWorker.class).setConstraints(conditions(context).build()).build());
    }

    static void cancel(Context context) {
        WorkManager work = WorkManager.getInstance(context.getApplicationContext());
        for (String name : new String[]{PERIODIC, NEW_PHOTO, MORE}) work.cancelUniqueWork(name);
    }

    private static Constraints.Builder conditions(Context context) {
        return new Constraints.Builder()
                .setRequiredNetworkType(PhotoBackup.wifiOnly(context) ? NetworkType.UNMETERED : NetworkType.CONNECTED)
                .setRequiresCharging(PhotoBackup.chargingOnly(context));
    }

    private static void plan(Context context, ExistingPeriodicWorkPolicy periodic, ExistingWorkPolicy once) {
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, periodic,
                new PeriodicWorkRequest.Builder(PhotoBackupWorker.class, PERIOD_HOURS, TimeUnit.HOURS)
                        .setConstraints(conditions(context).build()).build());
        waitForPhoto(context, once);
    }

    private static void waitForPhoto(Context context, ExistingWorkPolicy policy) {
        Constraints whenThereIsOne = conditions(context)
                .addContentUriTrigger(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, true)
                .addContentUriTrigger(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, true)
                // A burst of photos is one run.
                .setTriggerContentUpdateDelay(1, TimeUnit.MINUTES)
                .setTriggerContentMaxDelay(10, TimeUnit.MINUTES)
                .build();
        WorkManager.getInstance(context).enqueueUniqueWork(NEW_PHOTO, policy,
                new OneTimeWorkRequest.Builder(PhotoBackupWorker.class).setConstraints(whenThereIsOne).addTag(NEW_PHOTO).build());
    }

    @NonNull
    @Override
    public Result doWork() {
        Context app = getApplicationContext();
        if (!PhotoBackup.enabled(app)) return Result.success();
        // Such a request fires once, so the next one is planned behind this run.
        if (getTags().contains(NEW_PHOTO)) waitForPhoto(app, ExistingWorkPolicy.APPEND_OR_REPLACE);
        PhotoBackupPass.Outcome out = PhotoBackup.run(app, BUDGET_MS, this::isStopped);
        if (out != null && out.more && !isStopped()) {
            WorkManager.getInstance(app).enqueueUniqueWork(MORE, ExistingWorkPolicy.APPEND_OR_REPLACE,
                    new OneTimeWorkRequest.Builder(PhotoBackupWorker.class).setConstraints(conditions(app).build()).build());
        }
        return out != null && PhotoBackupRules.PROBLEM_SERVER.equals(out.problem) ? Result.retry() : Result.success();
    }
}
