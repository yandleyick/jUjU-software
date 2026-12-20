CREATE TABLE `devices` (
	`id` text PRIMARY KEY NOT NULL,
	`keyHash` text NOT NULL,
	`person` text NOT NULL,
	`platform` text NOT NULL,
	`seen` integer NOT NULL,
	FOREIGN KEY (`person`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `devices_keyHash_unique` ON `devices` (`keyHash`);--> statement-breakpoint
CREATE INDEX `devices_person` ON `devices` (`person`);--> statement-breakpoint
CREATE TABLE `links` (
	`state` text PRIMARY KEY NOT NULL,
	`device` text NOT NULL,
	`verifier` text,
	`pinHash` text,
	`discordId` text,
	`discord` text,
	`expires` integer NOT NULL,
	FOREIGN KEY (`device`) REFERENCES `devices`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `links_device_unique` ON `links` (`device`);--> statement-breakpoint
CREATE TABLE `friends` (
	`a` text NOT NULL,
	`b` text NOT NULL,
	`sender` text NOT NULL,
	`accepted` integer NOT NULL,
	`sent` integer NOT NULL,
	PRIMARY KEY(`a`, `b`),
	FOREIGN KEY (`a`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`b`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `friends_b` ON `friends` (`b`);--> statement-breakpoint
CREATE TABLE `pairs` (
	`hash` text PRIMARY KEY NOT NULL,
	`person` text NOT NULL,
	`expires` integer NOT NULL,
	FOREIGN KEY (`person`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `pairs_person_unique` ON `pairs` (`person`);--> statement-breakpoint
CREATE TABLE `people` (
	`id` text PRIMARY KEY NOT NULL,
	`code` text NOT NULL,
	`name` text NOT NULL,
	`discordId` text,
	`discord` text,
	`created` integer NOT NULL
);
--> statement-breakpoint
CREATE UNIQUE INDEX `people_code_unique` ON `people` (`code`);--> statement-breakpoint
CREATE UNIQUE INDEX `people_discordId_unique` ON `people` (`discordId`);--> statement-breakpoint
CREATE TABLE `quotas` (
	`id` text PRIMARY KEY NOT NULL,
	`uses` integer NOT NULL,
	`expires` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX `quota_expiry` ON `quotas` (`expires`);--> statement-breakpoint
CREATE TABLE `rooms` (
	`id` text PRIMARY KEY NOT NULL,
	`host` text NOT NULL,
	`device` text NOT NULL,
	`title` text NOT NULL,
	`media` text NOT NULL,
	`duration` real NOT NULL,
	`position` real NOT NULL,
	`paused` integer NOT NULL,
	`seq` integer NOT NULL,
	`updated` integer NOT NULL,
	`expires` integer NOT NULL,
	FOREIGN KEY (`host`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`device`) REFERENCES `devices`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `rooms_host_unique` ON `rooms` (`host`);--> statement-breakpoint
CREATE INDEX `room_expiry` ON `rooms` (`expires`);--> statement-breakpoint
CREATE TABLE `seats` (
	`room` text NOT NULL,
	`guest` text NOT NULL,
	`joined` integer NOT NULL,
	`ready` integer NOT NULL,
	`seen` integer NOT NULL,
	PRIMARY KEY(`room`, `guest`),
	FOREIGN KEY (`room`) REFERENCES `rooms`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`guest`) REFERENCES `people`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `guests` ON `seats` (`guest`);