#!/usr/bin/python3
# coding=UTF-8

import argparse
import getpass
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.firefox import GeckoDriverManager

TIMEFORMAT = "%H:%M"

LESSON_BASE_URL = "https://schalter.asvz.ch"

SPORTFAHRPLAN_BASE_URL = "https://asvz.ch/426-sportfahrplan"

CREDENTIALS_FILENAME = ".asvz-bot.json"
CREDENTIALS_ORG = "organisation"
CREDENTIALS_UNAME = "username"
CREDENTIALS_PW = "password"

ETH_ORGANISATION_NAME = "ETH Zürich"
UZH_ORGANISATION_NAME = "Universität Zürich"
ZHAW_ORGANISATION_NAME = "ZHAW - Zürcher Hochschule für Angewandte Wissenschaften"
PHZH_ORGANISATION_NAME = "PH Zürich - Pädagogische Hochschule Zürich"
ASVZ_ORGANISATION_NAME = "ASVZ"
SWITCH_EDUID_ORGANISATION_NAME = "SWITCH edu-ID"

# organisation name as displayed by SwitchAAI
ORGANISATIONS = {
    "ETH": ETH_ORGANISATION_NAME,
    "UZH": UZH_ORGANISATION_NAME,
    "ZHAW": ZHAW_ORGANISATION_NAME,
    "PHZH": PHZH_ORGANISATION_NAME,
    "ASVZ": ASVZ_ORGANISATION_NAME,
    "EDUID": SWITCH_EDUID_ORGANISATION_NAME,
}

WEEKDAYS = {
    "Mo": "Monday",
    "Tu": "Tuesday",
    "We": "Wednesday",
    "Th": "Thursday",
    "Fr": "Friday",
    "Sa": "Saturday",
    "Su": "Sunday",
}

LEVELS = {
    "Alle": 2104,
    "Einsteiger": 691,
    "Einsteiger + Mittlere": 2184,
    "Einsteiger 1": 914,
    "Einsteiger 1 + 2": 697,
    "Einsteiger 2": 722,
    "Einsteiger 2 + Mittlere": 2375,
    "Mittlere": 880,
    "Mittlere + Fortgeschrittene": 2110,
    "Fortgeschrittene": 726,
}

FACILITIES = {
    "CAB Move": 45614,
    "Online": 294542,
    "PH Zürich": 45583,
    "Rämibühl": 45573,
    "Rämistrasse 80": 45574,
    "Sport Center Fluntern": 45575,
    "Sport Center Hönggerberg": 45598,
    "Sport Center Irchel": 45577,
    "Sport Center Polyterrasse": 45594,
    "Sport Center Winterthur": 45610,
    "Sport Center Gloriarank": 490960,
    "Toni-Areal": 45568,
    "Wädenswil Kraft-/Cardio-Center": 45613,
    "Winterthur Kanti Büelrain": 198525,
    "Relax CAB": 45592,
    "Relax Hönggerberg": 59727,
    "Relax Uniturm": 45595,
    "Riesbach": 45570,
    "Bad City": 45604,
    "Bad Oerlikon": 45590,
    "Bad Bungertwies": 45602,
}

DEBUG = os.getenv("ASVZ_DEBUG") == "true"

logging.basicConfig(
    format="%(asctime)s.%(msecs)03d %(levelname)-8s %(message)s",
    level=logging.DEBUG if DEBUG else logging.INFO,
    datefmt="%Y-%m-%d %H:%M:%S",
)


def str_to_bool(val: Optional[str]) -> Optional[bool]:
    if val is None or val == "":
        return None
    return val.lower() == "true"


class EnvVariables:
    """
    Reads asvz-bot specific environment variables.
    Env variable names are prefixed with "ASVZ_", in order to prevent accidental collisions.
    """

    # Enrollment type, e.g. training, lesson, event
    enrollment_type: Optional[str] = os.environ.get("ASVZ_ENROLLMENT_TYPE") or None

    # Credential values
    cred_organization: Optional[str] = os.environ.get("ASVZ_ORGANIZATION") or None
    cred_username: Optional[str] = os.environ.get("ASVZ_USERNAME") or None
    cred_password: Optional[str] = os.environ.get("ASVZ_PASSWORD") or None
    save_credentials: Optional[bool] = str_to_bool(
        os.environ.get("ASVZ_SAVE_CREDENTIALS")
    )
    recurring_event: Optional[bool] = str_to_bool(
        os.environ.get("ASVZ_RECURRING_EVENT")
    )

    # Lesson values
    lesson_id: Optional[str] = os.environ.get("ASVZ_LESSON_ID") or None

    # Training values
    week_day: Optional[str] = os.environ.get("ASVZ_WEEKDAY") or None
    start_time: Optional[str] = os.environ.get("ASVZ_START_TIME") or None
    facility: Optional[str] = os.environ.get("ASVZ_FACILITY") or None
    level: Optional[str] = os.environ.get("ASVZ_LEVEL") or None
    sport_id: Optional[str] = os.environ.get("ASVZ_SPORT_ID") or None
    trainer: Optional[str] = os.environ.get("ASVZ_TRAINER") or None

    # Retry settings
    retry_full: Optional[bool] = str_to_bool(os.environ.get("ASVZ_RETRY_FULL"))


IMPLICIT_WAIT_SECONDS = 15

NO_SUCH_ELEMENT_ERR_MSG = "Element on website not found! This may happen when the website was updated recently."


LESSON_ENROLLMENT_NUMBER_REGEX = re.compile(r".*Platz\-Nr\.\s(\d+).*")

SWITCH_EDU_ID_USERNAME_XPATH = "//input[@id='username']"
SWITCH_EDU_ID_PASSWORD_XPATH = "//input[@id='password']"

# The SWITCH edu-ID login form uses id="username"/"password". The ETH login
# form (access.ethz.ch) moved to Siemens DXA fields in 2026, whose ids are
# "com.siemens.dxa.applications.web.authn.challenging.username" resp.
# "...challenging.response". Match both variants.
DEFAULT_USERNAME_XPATH = (
    "//input[@id='username' or contains(@id, 'challenging.username')]"
)
DEFAULT_PASSWORD_XPATH = (
    "//input[@id='password' or contains(@id, 'challenging.response')]"
)

# The ASVZ login portal (id.asvz.ch) introduced in 2026 hides the actual login
# option behind a collapsible "Switch_AAI/ASVZ-ID" section.
ASVZ_LOGIN_PORTAL_SECTION_XPATH = (
    "//button[contains(., 'Switch_AAI') or contains(., 'ASVZ-ID')]"
)
ASVZ_LOGIN_PORTAL_OPTION_XPATH = "//button[normalize-space(.)='Switch_AAI/ASVZ-ID']"


class AsvzBotException(Exception):
    pass


@contextmanager
def implicit_wait_disabled(driver):
    """Temporarily disable Selenium's implicit wait.

    Implicit waits multiply every polling step of WebDriverWait/EC, making
    login and consent handling unnecessarily slow whenever an element is
    absent. Restore the default wait afterwards.
    """
    driver.implicitly_wait(0)
    try:
        yield
    finally:
        driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)


class CredentialsManager:
    def __init__(self, org, uname, password, save_credentials):

        self.credential_file = Path(__file__).resolve().parent / CREDENTIALS_FILENAME
        self.credentials = self.__load()
        if self.credentials is None:
            if org is None or uname is None:
                raise AsvzBotException("Not all required credentials are supplied")

            logging.info("Loading credentials from arguments")
            if password is None:
                password = getpass.getpass("Organisation password:")

            self.credentials = {
                CREDENTIALS_ORG: ORGANISATIONS[org],
                CREDENTIALS_UNAME: uname,
                CREDENTIALS_PW: password,
            }
        elif org is not None or uname is not None:
            logging.info(
                "Overwriting credentials loaded from local store with arguments"
            )
            if org is not None:
                self.credentials[CREDENTIALS_ORG] = ORGANISATIONS[org]
            if uname is not None:
                self.credentials[CREDENTIALS_UNAME] = uname

            if password is None:
                password = getpass.getpass("Organisation password:")
            if password is not None and len(password) > 0:
                self.credentials[CREDENTIALS_PW] = password
        else:
            logging.info("Loaded credentials from local store")

        if save_credentials:
            logging.info("Storing credentials in local store")
            self.__store()

    def get(self):
        return self.credentials

    def __store(self):
        with open(self.credential_file, "w") as f:
            json.dump(
                self.credentials,
                f,
            )

    def __load(self):
        creds = self.credential_file
        if not creds.is_file():
            return None

        with open(self.credential_file, "r") as f:
            data = json.load(f)
            if (
                CREDENTIALS_ORG not in data
                or CREDENTIALS_UNAME not in data
                or CREDENTIALS_PW not in data
            ):
                return None
            return data


class AsvzEnroller:
    @classmethod
    def from_lesson_attributes(
        cls,
        geckodriver_path,
        weekday,
        start_time,
        trainer,
        facility,
        level,
        sport_id,
        proxy_url,
        creds,
        headless=True,
        retry_full=False,
        dry_run=False,
    ):
        today = datetime.today()
        weekday_int = time.strptime(WEEKDAYS[weekday], "%A").tm_wday
        weekday_date = today + timedelta((weekday_int - today.weekday()) % 7)
        if level is not None:
            str_level = f"f[2]=niveau:{LEVELS[level]}&"
        else:
            str_level = ""
        sport_url = (
            f"{SPORTFAHRPLAN_BASE_URL}?"
            + f"f[0]=sport:{sport_id}&"
            + f"f[1]=facility:{FACILITIES[facility]}&"
            + str_level
            + f"date={weekday_date.year}-{weekday_date.month:02d}-{weekday_date.day:02d} {start_time.hour:02d}:{start_time.minute:02d}"
        )
        logging.info("Searching lesson on '{}'".format(sport_url))

        lesson_url = None
        driver = None
        try:
            driver = AsvzEnroller.get_driver(geckodriver_path, proxy_url, headless)
            driver.get(sport_url)
            driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)

            day_ele = driver.find_element(
                By.XPATH, "//div[@class='teaser-list-calendar__day']"
            )

            if trainer:
                lesson = day_ele.find_element(
                    By.XPATH,
                    ".//li[@class='btn-hover-parent'][contains(., '{}')]".format(
                        trainer,
                    ),
                )
            else:
                lesson = day_ele.find_element(
                    By.XPATH, ".//li[@class='btn-hover-parent']"
                )
            logging.debug("Found lesson")

            lesson_url = lesson.find_element(
                By.XPATH, ".//a[starts-with(@href, '{}')]".format(LESSON_BASE_URL)
            ).get_attribute("href")
            logging.debug(f"Found lesson url: {lesson_url}")

            # When there is no lesson on the requested day, the ASVZ webpage returns the first lesson on the next day with lessons.
            driver.get(lesson_url)
            driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)
            lesson_start = AsvzEnroller.__get_enrollment_and_start_time(driver)[1]
            expected_lesson_start = datetime(
                weekday_date.year,
                weekday_date.month,
                weekday_date.day,
                start_time.hour,
                start_time.minute,
            )
            if lesson_start != expected_lesson_start:
                logging.error(
                    "No lesson on the specified date and time! Most likely, the lesson is cancelled or you are trying to enroll on a holiday."
                )
                raise AsvzBotException("No lesson on the specified date and time")

        except NoSuchElementException:
            logging.error(
                "Lesson not found! Make sure the lesson is visible on the above URL and the name of the trainer matches."
            )
            raise AsvzBotException("Lesson not found")
        finally:
            if driver is not None:
                driver.quit()

        return cls(
            geckodriver_path,
            lesson_url,
            creds,
            proxy_url,
            headless,
            retry_full,
            dry_run,
        )

    @staticmethod
    def get_driver(geckodriver_path=None, proxy_url=None, headless=True):
        # Create FirefoxOptions instance
        options = Options()
        options.add_argument("--private")  # For private browsing
        if headless:
            options.add_argument("--headless")  # For headless mode
        options.add_argument(
            "--no-sandbox"
        )  # Required for running as root user in Docker container
        options.add_argument(
            "--disable-dev-shm-usage"
        )  # Required for running as root user in Docker container
        options.set_preference("intl.accept_languages", "de")
        # Return as soon as the DOM is ready instead of waiting for every
        # resource, and skip images: a big speed-up on low-powered hosts
        # (e.g. a NAS running several browsers at once).
        options.set_capability("pageLoadStrategy", "eager")
        options.set_preference("permissions.default.image", 2)

        if proxy_url is not None:
            # Set proxy if specified
            options.set_preference("network.proxy.type", 1)
            options.set_preference("network.proxy.http", proxy_url)
            options.set_preference(
                "network.proxy.http_port", 8080
            )  # Default port; adjust if necessary
            options.set_preference("network.proxy.ssl", proxy_url)
            options.set_preference(
                "network.proxy.ssl_port", 8080
            )  # Default port; adjust if necessary

        # Initialize Firefox WebDriver
        return webdriver.Firefox(service=Service(geckodriver_path), options=options)

    @staticmethod
    def wait_until(target_time):
        """
        Sleep-resistant wait that handles laptop sleep/hibernation.
        Constantly recalculates remaining time and wakes up early for final approach.
        """
        # Wake up 5 minutes before enrollment to be ready
        final_wakeup_time = target_time - timedelta(seconds=300)

        # During long waits, check every 30 minutes to handle laptop sleep
        check_interval_seconds = 1800

        while True:
            current_time = datetime.now()
            remaining_seconds = (final_wakeup_time - current_time).total_seconds()

            # If we've reached or passed the wakeup time, we're done
            if remaining_seconds <= 0:
                logging.info(
                    f"Ready for enrollment at {datetime.now().strftime('%H:%M:%S')}"
                )
                return

            # If less than 10 minutes remain, enter "precise mode"
            if remaining_seconds <= 600:
                logging.info(
                    f"Entering precise wait mode. {remaining_seconds:.1f} seconds until enrollment window."
                )
                # In precise mode, check every 10 seconds to stay accurate
                while True:
                    current_time = datetime.now()
                    remaining_seconds = (
                        final_wakeup_time - current_time
                    ).total_seconds()

                    if remaining_seconds <= 0:
                        logging.info(
                            f"Ready for enrollment at {datetime.now().strftime('%H:%M:%S')}"
                        )
                        return

                    # Sleep for small intervals, but no more than what's remaining
                    sleep_time = min(10, max(0.1, remaining_seconds))
                    time.sleep(sleep_time)

            # Long wait mode: sleep for check_interval, then recalculate
            # This handles laptop sleep by constantly checking wall-clock time
            sleep_time = min(check_interval_seconds, remaining_seconds)

            hours_remaining = remaining_seconds / 3600
            if hours_remaining >= 1:
                logging.info(
                    f"Enrollment in {hours_remaining:.1f} hours. Next check in {sleep_time / 60:.1f} minutes."
                )
            else:
                logging.info(
                    f"Enrollment in {remaining_seconds / 60:.1f} minutes. Next check in {sleep_time / 60:.1f} minutes."
                )

            time.sleep(sleep_time)

            # After sleep, immediately recalculate to detect if laptop was asleep
            new_current_time = datetime.now()
            actual_elapsed = (new_current_time - current_time).total_seconds()

            if actual_elapsed > sleep_time * 1.5:
                # Laptop likely went to sleep
                logging.warning(
                    f"Detected {actual_elapsed - sleep_time:.0f}s time jump. Laptop may have been sleeping. Recalculating..."
                )

    def __init__(
        self,
        geckodriver,
        lesson_url,
        creds,
        proxy_url=None,
        headless=True,
        retry_full=False,
        dry_run=False,
    ):
        self.geckodriver = geckodriver
        self.lesson_url = lesson_url
        self.creds = creds
        self.proxy_url = proxy_url
        self.headless = headless
        self.retry_full = retry_full
        self.dry_run = dry_run

        logging.info(
            "Summary:\n\tOrganisation: {}\n\tUsername: {}\n\tPassword: {}\n\tLesson: {}".format(
                self.creds[CREDENTIALS_ORG],
                self.creds[CREDENTIALS_UNAME],
                "*" * len(self.creds[CREDENTIALS_PW]),
                self.lesson_url,
            )
        )

    def enroll(self):
        logging.info("Checking login credentials")
        driver = None
        try:
            # Phase 1: Initial Discovery
            # We log in now to verify credentials and key timings (enrollment start, lesson start)
            driver = AsvzEnroller.get_driver(
                self.geckodriver, self.proxy_url, self.headless
            )
            driver.get(self.lesson_url)
            driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)
            self.__organisation_login(driver)
            (
                self.enrollment_start,
                self.lesson_start,
            ) = AsvzEnroller.__get_enrollment_and_start_time(driver)

            # Phase 2: Enrollment Check
            enrolled_check = AsvzEnroller.__check_enrollment(driver)
            if enrolled_check["success"]:
                logging.info("You are already enrolled. Skipping enrollment.")
                return

            if self.lesson_start < datetime.now():
                logging.info("The selected lesson is in the past. Skipping enrollment.")
                return

            logging.info(
                f"Enrollment starts at {self.enrollment_start.strftime('%d.%m.%Y %H:%M:%S')}"
            )

            # Dry run: credentials and the lesson page have been validated.
            # Stop here so that no enrollment is actually submitted.
            if self.dry_run:
                logging.info(
                    "DRY RUN: login and lesson lookup succeeded. Skipping enrollment."
                )
                return

            # Phase 2: The Wait (Sleep vs Pre-Warm)
            # If enrollment is far away (> 5 mins), close browser to save resources and sleep.
            # We wake up 2 minutes before to "pre-warm".

            now = datetime.now()
            pre_warm_buffer = timedelta(minutes=2)

            # If we have more than (Pre-Warm + 3 mins) time, we can afford to close and sleep.
            if self.enrollment_start - now > (pre_warm_buffer + timedelta(minutes=3)):
                logging.info(
                    "Enrollment is far away. Closing browser/session to save resources."
                )
                session_cookies = driver.get_cookies()
                logging.debug(
                    f"Saved {len(session_cookies)} session cookies for later reuse"
                )
                driver.quit()
                driver = None

                wakeup_time = self.enrollment_start - pre_warm_buffer
                logging.info(
                    f"Going to sleep until {wakeup_time.strftime('%H:%M:%S')} (Pre-warm time)."
                )
                AsvzEnroller.wait_until(wakeup_time)

                # Re-Awaken: Launch and Login ~2 mins before
                logging.info("Waking up! Pre-warming browser and session...")
                driver = AsvzEnroller.get_driver(
                    self.geckodriver, self.proxy_url, self.headless
                )
                driver.get(self.lesson_url)
                driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)
                self.__restore_session_cookies(driver, session_cookies)
                self.__organisation_login(driver)

                # Verify we are on the correct page
                if driver.current_url != self.lesson_url:
                    driver.get(self.lesson_url)

            # Phase 3: The Hover (Keeping Session Alive & Ready)
            # We are now < 5 minutes away. We keep the browser open.

            # Only wait if enrollment hasn't started yet
            if datetime.now() < self.enrollment_start:
                time_until_start = (
                    self.enrollment_start - datetime.now()
                ).total_seconds()
                logging.info(
                    f"Standing by. Enrollment opens in {time_until_start:.0f} seconds."
                )

                # Sleep directly until shortly before the window opens instead of
                # waking up every second.
                reactor_start = self.enrollment_start - timedelta(milliseconds=100)
                sleep_seconds = (reactor_start - datetime.now()).total_seconds()
                if sleep_seconds > 0:
                    time.sleep(sleep_seconds)
                logging.info("Approaching target time. Preparing to enroll...")
            else:
                logging.info("Enrollment window is already open")

            # Phase 4: The Strike
            # We use an atomic JavaScript injection to bypass Selenium's round-trip latency.
            # This combines detection and clicking into a single operation inside the browser.

            logging.info("Starting enrollment sequence (Atomic JS mode)")

            # Strike as early as possible. The reactor below polls for the
            # register button itself, so no slow pre-checks (free-spot polling
            # or re-login) are done here: they previously delayed the click by
            # minutes whenever the clock had drifted, missing the window.
            if datetime.now() > self.enrollment_start:
                late_by = (datetime.now() - self.enrollment_start).total_seconds()
                logging.info(
                    f"Enrollment window already open (late by {late_by:.0f}s); striking immediately."
                )

            try:
                # --- Reactive Polling Mode ---
                logging.info(
                    f"Target Time: {self.enrollment_start.strftime('%H:%M:%S.%f')[:-3]}"
                )

                # Wait until T-0.1s to start the reactor
                waittime = self.enrollment_start - timedelta(milliseconds=100)
                wait_seconds = (waittime - datetime.now()).total_seconds()
                if wait_seconds > 0:
                    logging.info(
                        f"Waiting for reactor start: {waittime.strftime('%H:%M:%S.%f')[:-3]}"
                    )
                    time.sleep(wait_seconds)

                logging.info("Engaging Reactor. Polling for button in browser...")

                clicked = False
                # If we are already late and hunting, don't keep the reactor for 5 mins
                timeout_seconds = (
                    15
                    if (
                        self.retry_full
                        and datetime.now()
                        > self.enrollment_start + timedelta(seconds=30)
                    )
                    else 300
                )
                end_time = datetime.now() + timedelta(seconds=timeout_seconds)

                # Reactor Loop: polling happens in JavaScript inside the browser,
                # so Selenium only has to make one call per chunk instead of
                # hundreds per second.
                while datetime.now() < end_time:
                    remaining = (end_time - datetime.now()).total_seconds()
                    if remaining <= 0:
                        break
                    result = self.__click_register_when_ready(
                        driver, min(2.0, remaining), poll_interval_ms=10
                    )

                    if result:
                        click_timestamp = result["clickedAt"]
                        click_time = datetime.fromtimestamp(click_timestamp / 1000.0)
                        reaction_time = (
                            click_time - self.enrollment_start
                        ).total_seconds()
                        logging.info(
                            f"CLICK! Time: {click_time.strftime('%H:%M:%S.%f')[:-3]} | Reaction: {reaction_time:.3f}s"
                        )

                        # 2. Verify if it stuck (Reactive Verification)
                        # Give the UI a moment (50ms) to react (disable button / spinner / navigation)
                        time.sleep(0.05)

                        # Check button state again
                        # If the button is STILL enabled, it means our click was rejected or ignored.
                        # We must RETRY immediately.
                        btn_state = driver.execute_script("""
                            var btn = document.getElementById('btnRegister');
                            if (!btn) return 'gone';
                            if (btn.disabled) return 'disabled';
                            return 'active';
                        """)

                        if btn_state == "active":
                            logging.warning(
                                "Click ignored (Button still active). RETRYING immediately!"
                            )
                            time.sleep(0.05)  # Small backoff to avoid spamming 400s
                            continue
                        else:
                            logging.info(f"Success? Button state is now: {btn_state}")
                            clicked = True
                            break

                if not clicked:
                    logging.error("Timed out waiting for register button.")
                    raise TimeoutException("Button never appeared")

                logging.info("Submitted enrollment request. Verifying result...")
                time.sleep(1.5)

                checks = AsvzEnroller.__check_enrollment(driver)

                if not checks["success"]:
                    logging.warning("Initial check failed. Waiting a bit more...")
                    time.sleep(3)
                    checks = AsvzEnroller.__check_enrollment(driver)

                if not checks["success"]:
                    logging.error("Failed to get positive enrollment result!")
                    # Just in case, try to print page source or something?
                    raise NoSuchElementException("Enrollment confirmation not found")

                self.__log_enrollment_success(checks)

            except TimeoutException:
                enrolled = False
                if self.retry_full:
                    logging.info(
                        "Initial rush missed. Entering 'Wait for Slot' mode..."
                    )
                    if self.__wait_for_slot_advanced(driver):
                        logging.info("Spot found and clicked. Verifying enrollment...")
                        time.sleep(1.5)
                        checks = AsvzEnroller.__check_enrollment(driver)
                        if checks["success"]:
                            enrolled = True
                            self.__log_enrollment_success(checks)
                        else:
                            logging.info("Retrying enrollment after spot found...")
                            enrolled = self.__run_strike_loop(driver)
                else:
                    logging.info(
                        "Place was taken or button didn't appear; waiting for a free spot..."
                    )
                    if self.__wait_for_free_places(driver):
                        logging.info("Free spot appeared, retrying enrollment...")
                        self.__organisation_login(driver)
                        enrolled = self.__run_strike_loop(driver)

                if not enrolled:
                    logging.error(
                        "Enrollment failed: no free spot / register button did not appear."
                    )
                    raise AsvzBotException("Enrollment failed")

        except NoSuchElementException:
            logging.error(NO_SUCH_ELEMENT_ERR_MSG)
            if driver is not None:
                logging.error(f"Current URL: {driver.current_url}")
            raise
        finally:
            if driver is not None:
                driver.quit()

    @staticmethod
    def __check_enrollment(driver):
        success = False
        enrollment_number = 0

        try:
            enrollment_container = driver.find_element(
                By.TAG_NAME, "app-enrollment-container"
            )

            enrollment_els = enrollment_container.find_elements(By.TAG_NAME, "span")

            for el in enrollment_els:
                text = el.get_attribute("innerHTML")
                if "Eingeschrieben" in text:
                    success = True
                if "Platz" in text:
                    match = LESSON_ENROLLMENT_NUMBER_REGEX.match(text)
                    if match:
                        enrollment_number = match.group(1)

        except NoSuchElementException:
            success = False

        return {"success": success, "enmbr": int(enrollment_number)}

    @staticmethod
    def __log_enrollment_success(checks):
        logging.info("Successfully enrolled. Train hard and have fun!")
        if checks["enmbr"] > 0:
            logging.info(f"Your enrollment number is {checks['enmbr']}")
        else:
            logging.warning(
                "Enrollment might have not been successful. Please check your E-Mail."
            )

    @staticmethod
    def __click_register_when_ready(driver, timeout_seconds, poll_interval_ms=10):
        """Wait for and click the register button inside the browser.

        Returns the click timestamp in milliseconds since epoch, or None if the
        button did not become available within ``timeout_seconds``. Keeping the
        polling loop in JavaScript avoids hundreds of Selenium round-trips per
        second and is much lighter on low-powered hosts.
        """
        timeout_seconds = max(0.1, timeout_seconds)
        driver.set_script_timeout(timeout_seconds + 10)
        script = """
        var done = arguments[arguments.length - 1];
        var timeoutMs = arguments[0];
        var pollMs = arguments[1];
        var deadline = Date.now() + timeoutMs;
        function attempt() {
            var btn = document.getElementById('btnRegister');
            if (btn && !btn.disabled && btn.offsetParent !== null) {
                var ts = Date.now();
                btn.click();
                done({clickedAt: ts});
                return;
            }
            if (Date.now() >= deadline) {
                done(null);
                return;
            }
            setTimeout(attempt, pollMs);
        }
        attempt();
        """
        return driver.execute_async_script(
            script, int(timeout_seconds * 1000), poll_interval_ms
        )

    @staticmethod
    def __restore_session_cookies(driver, cookies):
        """Restore session cookies after a browser restart to avoid re-login."""
        if not cookies:
            return

        added = 0
        for cookie in cookies:
            cleaned = {
                key: cookie[key]
                for key in (
                    "name",
                    "value",
                    "path",
                    "domain",
                    "secure",
                    "httpOnly",
                    "expiry",
                )
                if key in cookie and cookie[key] is not None
            }
            try:
                driver.add_cookie(cleaned)
                added += 1
            except Exception as e:
                logging.debug(f"Could not restore cookie {cookie.get('name')}: {e}")

        if added:
            logging.info(f"Restored {added} session cookies to reuse login")
            driver.refresh()

    @staticmethod
    def get_lesson_start_time(driver):
        """Public helper used by maintenance scripts to read a lesson's start time."""
        return AsvzEnroller.__get_lesson_time(driver)

    @staticmethod
    def __get_enrollment_and_start_time(driver):
        try:
            try:
                driver.find_element(By.TAG_NAME, "app-page-not-found")
            except NoSuchElementException:
                pass
            else:
                logging.error("Lesson not found! Please check your lesson details")
                raise AsvzBotException("Lesson not found")

            enrollment_start = AsvzEnroller.__get_enrollment_time(driver)
            lesson_start = AsvzEnroller.__get_lesson_time(driver)
        except NoSuchElementException as e:
            logging.error(NO_SUCH_ELEMENT_ERR_MSG)
            raise e

        return (enrollment_start, lesson_start)

    @staticmethod
    def __get_enrollment_time(driver):
        try:
            enrollment_interval_raw = driver.find_element(
                By.XPATH, "//dl[contains(., 'Einschreibezeitraum')]/dd"
            )
        except NoSuchElementException:
            # If no section called "Einschreibezeitraum" is found, look for "dl" with "Anmeldezeitraum"
            enrollment_interval_raw = driver.find_element(
                By.XPATH, "//dl[contains(., 'Anmeldezeitraum')]/dd"
            )

        # enrollment_interval_raw is like 'Mo, 04.12.2023 10:00 - Di, 26.12.2023 23:59'
        enrollment_start_raw = (
            enrollment_interval_raw.get_attribute("innerHTML")
            .split("-")[0]
            .split(",")[1]
            .strip()
        )

        try:
            enrollment_start = datetime.strptime(enrollment_start_raw, "%d.%m.%Y %H:%M")
        except ValueError as e:
            logging.error(e)
            raise AsvzBotException(
                "Failed to parse enrollment start time: '{}'".format(
                    enrollment_start_raw
                )
            )

        logging.info(
            "Enrollment starts {}".format(
                enrollment_start.strftime("on %d.%m.%Y at %H:%M:%S")
            )
        )
        return enrollment_start

    @staticmethod
    def __get_lesson_time(driver):
        try:
            lesson_interval_raw = driver.find_element(
                By.XPATH, "//dl[contains(., 'Datum/Zeit')]/dd"
            )
        except NoSuchElementException:
            # If no section called "Datum/Zeit" is found, look for "dt" with "Lektionen"
            lesson_interval_raw = driver.find_element(
                By.XPATH, "//dt[contains(., 'Lektionen')]/following-sibling::dd[1]"
            )

        # lesson_interval_raw is like 'Mo, 10.05.2021 06:55 - 08:05'
        lesson_start_raw = (
            lesson_interval_raw.get_attribute("innerHTML")
            .split("-")[0]
            .split(",")[1]
            .strip()
        )

        try:
            lesson_start = datetime.strptime(lesson_start_raw, "%d.%m.%Y %H:%M")
        except ValueError as e:
            logging.error(e)
            raise AsvzBotException(
                "Failed to parse lesson start time: '{}'".format(lesson_start_raw)
            )

        logging.info(
            "Lesson starts {}".format(lesson_start.strftime("on %d.%m.%Y at %H:%M:%S"))
        )
        return lesson_start

    def __organisation_login(self, driver):
        logging.debug("Start login process")

        # Check if we are already logged in (no login button)
        login_btn_xpath = "//button[@class='btn btn-default' and @title='Login'] | //a[@class='btn btn-default' and @title='Login & Anmelden']"
        try:
            with implicit_wait_disabled(driver):
                WebDriverWait(driver, 10).until(
                    EC.element_to_be_clickable((By.XPATH, login_btn_xpath))
                ).click()
        except TimeoutException:
            logging.info(
                "Login button not found or already logged in. Skipping login step."
            )
            return

        logging.info("Login to '{}'".format(self.creds[CREDENTIALS_ORG]))

        # The login flow can be very slow on low-powered hosts (e.g. a NAS
        # running several browsers at once), so retry the navigation a few
        # times before giving up.
        attempts = 3
        for attempt in range(1, attempts + 1):
            try:
                self.__navigate_and_submit_login(driver)
                break
            except TimeoutException:
                if attempt == attempts:
                    raise
                logging.warning(
                    "Login navigation timed out (attempt {}/{}). Reloading and retrying...".format(
                        attempt, attempts
                    )
                )
                driver.get(self.lesson_url)
                driver.implicitly_wait(IMPLICIT_WAIT_SECONDS)
                try:
                    with implicit_wait_disabled(driver):
                        WebDriverWait(driver, 10).until(
                            EC.element_to_be_clickable((By.XPATH, login_btn_xpath))
                        ).click()
                except TimeoutException:
                    logging.info(
                        "Login button no longer present; assuming already logged in."
                    )
                    break

        logging.info("Submitted login credentials")

        # Some identity providers (e.g. ETH) show an attribute-release consent
        # page ("Datenweitergabe bestätigen") that has to be accepted before the
        # login can complete.
        self.__accept_attribute_release(driver)

        # Wait up to 60 seconds for the redirect back to ASVZ
        try:
            WebDriverWait(driver, 60).until(
                lambda d: d.current_url.startswith(LESSON_BASE_URL)
            )

            # Wait for OAuth callback to finish (URL shouldn't contain /tn/auth)
            def auth_finished(d):
                url = d.current_url
                return "/tn/auth" not in url and "code=" not in url

            WebDriverWait(driver, 60).until(auth_finished)

            logging.info("Valid login credentials")

            if driver.current_url != self.lesson_url:
                logging.info(
                    f"Redirected to {driver.current_url}. Navigating back to lesson page: {self.lesson_url}"
                )
                driver.get(self.lesson_url)
                WebDriverWait(driver, 20).until(
                    lambda d: d.current_url == self.lesson_url
                )
        except Exception as e:
            logging.warning(
                "Authentication might have failed. Current URL is '{}'. Exception: {}".format(
                    driver.current_url, e
                )
            )

    def __navigate_and_submit_login(self, driver):
        """Walk the login portal and submit credentials with implicit wait disabled."""
        with implicit_wait_disabled(driver):
            self.__navigate_and_submit_login_inner(driver)

    def __navigate_and_submit_login_inner(self, driver):
        """Walk the login portal and submit the credentials (may raise TimeoutException)."""
        # Since 2026 clicking the login button redirects to the ASVZ login
        # portal (id.asvz.ch) before reaching the actual login form.
        self.__pass_asvz_login_portal(driver)

        if self.creds[CREDENTIALS_ORG] == ASVZ_ORGANISATION_NAME:
            self.__organisation_login_asvz(driver)
        else:
            WebDriverWait(driver, 60).until(
                EC.element_to_be_clickable(
                    (
                        By.XPATH,
                        "//button[@class='btn btn-warning btn-block' and @title='SwitchAai Account Login']",
                    )
                )
            ).click()

            # Wait for the SwitchAAI page to load
            organization = WebDriverWait(driver, 60).until(
                EC.presence_of_element_located(
                    (By.XPATH, "//input[@id='userIdPSelection_iddtext']")
                )
            )

            # Ensure the field is interactable
            WebDriverWait(driver, 20).until(
                EC.element_to_be_clickable(
                    (By.XPATH, "//input[@id='userIdPSelection_iddtext']")
                )
            )

            organization.send_keys("{}a".format(Keys.CONTROL))
            organization.send_keys(self.creds[CREDENTIALS_ORG])
            organization.send_keys(Keys.ENTER)

            # Wait for navigation to the organization's login page
            time.sleep(3)

            if (
                self.creds[CREDENTIALS_ORG] == SWITCH_EDUID_ORGANISATION_NAME
                or self.creds[CREDENTIALS_ORG] == UZH_ORGANISATION_NAME
            ):
                self.__organisation_login_switch_eduid(driver)
            else:
                self.__organisation_login_default(driver)

    def __pass_asvz_login_portal(self, driver):
        """
        Since 2026 the ASVZ login button redirects to the ASVZ login portal
        (id.asvz.ch). There, the "Switch_AAI/ASVZ-ID" section must be expanded
        before the actual login option becomes clickable. This helper performs
        those steps if the portal is present, otherwise it is a no-op (legacy
        flow).
        """
        try:
            WebDriverWait(driver, 60).until(
                EC.presence_of_element_located(
                    (By.XPATH, ASVZ_LOGIN_PORTAL_SECTION_XPATH)
                )
            )
        except TimeoutException:
            logging.debug("ASVZ login portal not detected; assuming legacy login page")
            return

        # Expand the collapsible section if the login option is not visible yet.
        if not driver.find_elements(By.XPATH, ASVZ_LOGIN_PORTAL_OPTION_XPATH):
            try:
                driver.find_element(By.XPATH, ASVZ_LOGIN_PORTAL_SECTION_XPATH).click()
            except Exception:
                logging.debug("Could not expand the Switch_AAI/ASVZ-ID section")

        try:
            WebDriverWait(driver, 30).until(
                EC.element_to_be_clickable((By.XPATH, ASVZ_LOGIN_PORTAL_OPTION_XPATH))
            ).click()
            logging.debug("Selected 'Switch_AAI/ASVZ-ID' on the ASVZ login portal")
        except TimeoutException:
            logging.debug("Switch_AAI/ASVZ-ID option not found on the login portal")

    def __organisation_login_asvz(self, driver):
        submitbtn = WebDriverWait(driver, 20).until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//button[@type='submit' and text()='Login']",
                )
            )
        )

        username_field = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, "//input[@id='AsvzId']"))
        )
        password_field = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, "//input[@id='Password']"))
        )
        username_field.send_keys(self.creds[CREDENTIALS_UNAME])
        password_field.send_keys(self.creds[CREDENTIALS_PW])

        submitbtn.click()

    def __organisation_login_switch_eduid(self, driver):
        username_field = WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.XPATH, SWITCH_EDU_ID_USERNAME_XPATH))
        )
        username_field.send_keys(self.creds[CREDENTIALS_UNAME])

        WebDriverWait(driver, 20).until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//button[@type='submit' and @id='login-button']",
                )
            )
        ).click()

        try:
            password_field = WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.XPATH, SWITCH_EDU_ID_PASSWORD_XPATH))
            )
            password_field.send_keys(self.creds[CREDENTIALS_PW])
        except (NoSuchElementException, TimeoutException):
            logging.error(
                "Failed to insert password. Please ensure that your username is an email address."
            )
            exit(1)

        WebDriverWait(driver, 20).until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//button[@type='submit' and @id='login-button']",
                )
            )
        ).click()

    def __organisation_login_default(self, driver):
        # Wait for the login form to be present. Supports both the SWITCH edu-ID
        # form (#username/#password) and the ETH Siemens DXA form.
        username_field = WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.XPATH, DEFAULT_USERNAME_XPATH))
        )

        # Wait for it to be interactable
        WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH, DEFAULT_USERNAME_XPATH))
        )

        password_field = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, DEFAULT_PASSWORD_XPATH))
        )

        submitbtn = WebDriverWait(driver, 20).until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//button[@type='submit']",
                )
            )
        )

        username_field.send_keys(self.creds[CREDENTIALS_UNAME])
        password_field.send_keys(self.creds[CREDENTIALS_PW])

        submitbtn.click()

    def __accept_attribute_release(self, driver):
        """Accept the identity provider's attribute-release consent page."""
        with implicit_wait_disabled(driver):
            self.__accept_attribute_release_inner(driver)

    def __accept_attribute_release_inner(self, driver):
        """Accept attribute release; no-op if no consent page appears.

        ETH (and possibly other providers) interpose a "Datenweitergabe
        bestätigen" page after authentication that must be accepted before the
        login redirects back to ASVZ.
        """
        consent = (
            By.XPATH,
            "//form[@id='formPermit']//button[@type='submit'] | "
            "//button[normalize-space(.)='Zustimmen']",
        )

        def consent_button_ready(d):
            # Login already completed, nothing to confirm.
            if d.current_url.startswith(LESSON_BASE_URL):
                return True
            return EC.element_to_be_clickable(consent)(d)

        try:
            ready = WebDriverWait(driver, 40).until(consent_button_ready)
        except TimeoutException:
            logging.debug("No attribute-release consent page detected")
            return

        if ready is True:
            return

        # The click occasionally does not register while the page is still
        # settling, so verify the consent page actually went away and retry.
        for attempt in range(3):
            ready.click()
            logging.info("Accepted attribute release (Datenweitergabe)")
            time.sleep(1.5)
            if not driver.find_elements(*consent):
                return
            logging.debug("Consent page still present, retrying")
            try:
                ready = WebDriverWait(driver, 5).until(consent_button_ready)
            except TimeoutException:
                return
            if ready is True:
                return

    def __wait_for_free_places(self, driver, timeout_seconds=600):
        """
        Wait until the lesson has a free spot, bounded by ``timeout_seconds``.

        Returns True once a free spot is available, or False if the wait timed
        out or the lesson has already started. It is only used as a fallback
        after a failed strike, so it never delays the initial attempt.
        """
        deadline = datetime.now() + timedelta(seconds=timeout_seconds)
        while True:
            num_free_spots_raw = driver.find_element(
                By.XPATH, "//dl[contains(., 'Freie Plätze')]/dd/span"
            )
            num_free_spots = int(num_free_spots_raw.get_attribute("innerHTML"))

            if num_free_spots > 0:
                # has free places
                return True

            if datetime.today() > self.lesson_start:
                logging.info("Lesson has started. Stopping wait for free spots.")
                return False

            if datetime.now() >= deadline:
                logging.info(
                    "No free spot appeared within {} minutes. Giving up.".format(
                        timeout_seconds // 60
                    )
                )
                return False

            retry_interval_sec = 60 if self.retry_full else 30
            remaining = (deadline - datetime.now()).total_seconds()
            sleep_sec = min(retry_interval_sec, max(1, remaining))
            logging.info(
                "Lesson is booked out. Rechecking in {:.0f} secs..".format(sleep_sec)
            )
            time.sleep(sleep_sec)
            driver.refresh()

    def __wait_for_slot_advanced(self, driver):
        """
        High-frequency hunting strategy with in-browser polling.

        One async WebDriver call watches the register button for up to three
        minutes inside the browser instead of making a round-trip every 200ms.
        """
        logging.info("Hunting for slots. Polling in browser at 200ms...")
        last_refresh = datetime.now()

        while datetime.now() < self.lesson_start:
            remaining_lesson = (self.lesson_start - datetime.now()).total_seconds()
            if remaining_lesson <= 0:
                break
            chunk_seconds = min(180.0, remaining_lesson)
            result = self.__click_register_when_ready(
                driver, chunk_seconds, poll_interval_ms=200
            )
            if result:
                logging.info(
                    "!!! SPOT DETECTED AND CLICKED !!! Check enrollment status..."
                )
                return True

            # Periodic session refresh (every 3 minutes)
            if (datetime.now() - last_refresh).total_seconds() >= 180:
                logging.debug("Refreshing session keep-alive...")
                driver.refresh()
                try:
                    self.__organisation_login(driver)
                except Exception:
                    pass
                last_refresh = datetime.now()

        logging.info("Lesson has started. Ending hunt.")
        return False

    def __run_strike_loop(self, driver):
        """Re-runs the atomic strike logic briefly after a spot is detected."""
        end_time = datetime.now() + timedelta(seconds=10)
        while datetime.now() < end_time:
            remaining = (end_time - datetime.now()).total_seconds()
            if remaining <= 0:
                break
            result = self.__click_register_when_ready(
                driver, min(2.0, remaining), poll_interval_ms=50
            )
            if result:
                logging.info("Click submitted!")
                time.sleep(2)
                checks = AsvzEnroller.__check_enrollment(driver)
                if checks["success"]:
                    self.__log_enrollment_success(checks)
                    return True
        return False


def parse_and_validate_start_time(start_time) -> datetime:
    try:
        return datetime.strptime(start_time, TIMEFORMAT)
    except ValueError:
        msg = "Invalid start time specified. Supported format is {}".format(TIMEFORMAT)
        raise argparse.ArgumentTypeError(msg)


def get_geckodriver_path(proxy_url=None):
    # Always use the pre-installed geckodriver in container
    system_path = "/usr/local/bin/geckodriver"

    import os

    if os.path.exists(system_path):
        logging.info(f"Using pre-installed geckodriver: {system_path}")
        return system_path
    else:
        logging.warning(
            f"Pre-installed geckodriver not found at {system_path}, falling back to WebDriver Manager"
        )

        # Your existing WebDriver Manager code as fallback
        if proxy_url is not None:
            logging.info(f"Using proxy: {proxy_url}")

        webdriver_manager = None
        try:
            webdriver_manager = GeckoDriverManager()
            driver_path = webdriver_manager.install()
            return driver_path
        except Exception as e:
            logging.error(f"Failed to get GeckoDriverManager: {e}")

        if webdriver_manager is None:
            logging.error("Failed to find firefox")
            exit(1)

        return webdriver_manager.install()


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "-org",
        "--organisation",
        choices=list(ORGANISATIONS.keys()),
        help="Name of your organisation.",
    )
    parser.add_argument(
        "-u",
        "--username",
        type=str,
        help="Organisation username",
    )
    parser.add_argument(
        "-p",
        "--password",
        type=str,
        help="Organisation password",
    )
    parser.add_argument(
        "-x", "--proxy", type=str, help="Proxy URL", required=False, default=None
    )
    parser.add_argument(
        "--save-credentials",
        default=False,
        action="store_true",
        help="Store your login credentials locally and reused them on the next run",
    )
    parser.add_argument(
        "--headless",
        default=not DEBUG,
        type=lambda x: str(x).lower() == "true",
        help="Run in headless mode (default: true, unless ASVZ_DEBUG is set)",
    )

    parser.add_argument(
        "--recurring",
        default=False,
        action="store_true",
        help="Wait for next enrollment after enrolling instead of stopping",
    )

    parser.add_argument(
        "--retry-full",
        default=False,
        action="store_true",
        help="If the lesson is full, keep checking until a spot opens up",
    )

    parser.add_argument(
        "--dry-run",
        default=False,
        action="store_true",
        help="Log in and validate the lesson/enrollment page without submitting an enrollment",
    )

    subparsers = parser.add_subparsers(
        dest="type", title="Enrollment type", help="Select the enrollment type"
    )

    parser_lesson = subparsers.add_parser("lesson", help="For lessons visited once")
    parser_lesson.add_argument(
        "lesson_id",
        type=int,
        help="ID of a particular lesson e.g. 200949 in https://schalter.asvz.ch/tn/lessons/200949",
    )

    parser_event = subparsers.add_parser("event", help="For one-time events")
    parser_event.add_argument(
        "event_id",
        type=int,
        help="ID of a particular event e.g. 536447 in https://schalter.asvz.ch/tn/events/536447",
    )

    parser_training = subparsers.add_parser(
        "training",
        help="For lessons visited periodically",
    )

    parser_training.add_argument(
        "-w",
        "--weekday",
        required=True,
        choices=list(WEEKDAYS.keys()),
        help="Day of the week of the lesson",
    )

    parser_training.add_argument(
        "-s",
        "--start-time",
        required=True,
        type=parse_and_validate_start_time,
        help="Time when the lesson starts e.g. '19:15'",
    )
    parser_training.add_argument(
        "-t",
        "--trainer",
        required=False,
        type=str,
        help="Trainer giving this lesson",
    )
    parser_training.add_argument(
        "-f",
        "--facility",
        required=True,
        choices=list(FACILITIES.keys()),
        help="Facility where the lesson takes place e.g. 'Sport Center Polyterrasse'",
    )
    parser_training.add_argument(
        "-l",
        "--level",
        required=False,
        choices=list(LEVELS.keys()),
        help="Level of the lesson e.g. 'Alle'",
    )
    parser_training.add_argument(
        "sport_id",
        type=int,
        help="Number at the end of link to a particular sport on ASVZ Sportfahrplan, e.g. 45743 in https://asvz.ch/426-sportfahrplan?f[0]=sport:45743 for volleyball",
    )

    parser.set_defaults(
        organisation=EnvVariables.cred_organization,
        username=EnvVariables.cred_username,
        password=EnvVariables.cred_password,
        save_credentials=EnvVariables.save_credentials
        if EnvVariables.save_credentials is not None
        else True,
        recurring=EnvVariables.recurring_event
        if EnvVariables.recurring_event is not None
        else False,
        type=EnvVariables.enrollment_type,
        lesson_id=EnvVariables.lesson_id,
        weekday=EnvVariables.week_day,
        start_time=parse_and_validate_start_time(EnvVariables.start_time)
        if EnvVariables.start_time is not None
        else None,
        trainer=EnvVariables.trainer,
        facility=EnvVariables.facility,
        level=EnvVariables.level,
        sport_id=EnvVariables.sport_id,
        retry_full=EnvVariables.retry_full
        if EnvVariables.retry_full is not None
        else False,
    )

    args = parser.parse_args()

    logging.info(f"Enrollment type: {args.type}")
    logging.info(f"Recurring mode: {args.recurring}")

    logging.debug("Start browser")

    creds = None
    try:
        creds = CredentialsManager(
            args.organisation, args.username, args.password, args.save_credentials
        ).get()
    except AsvzBotException as e:
        logging.error(e)
        exit(1)

    geckodriver_path = get_geckodriver_path(args.proxy)

    def build_enroller():
        if args.type == "lesson":
            lesson_url = "{}/tn/lessons/{}".format(LESSON_BASE_URL, args.lesson_id)
            return AsvzEnroller(
                geckodriver_path,
                lesson_url,
                creds,
                args.proxy,
                args.headless,
                args.retry_full,
                args.dry_run,
            )
        if args.type == "event":
            lesson_url = "{}/tn/events/{}".format(LESSON_BASE_URL, args.event_id)
            return AsvzEnroller(
                geckodriver_path,
                lesson_url,
                creds,
                args.proxy,
                args.headless,
                args.retry_full,
                args.dry_run,
            )
        if args.type == "training":
            return AsvzEnroller.from_lesson_attributes(
                geckodriver_path,
                args.weekday,
                args.start_time,
                args.trainer,
                args.facility,
                args.level,
                args.sport_id,
                args.proxy,
                creds,
                args.headless,
                args.retry_full,
                args.dry_run,
            )
        raise AsvzBotException("Unknown enrollment type: '{}'".format(args.type))

    try:
        retry_minutes = int(os.getenv("ASVZ_RECURRING_RETRY_MINUTES", "360"))
    except ValueError:
        retry_minutes = 360
    recurring_retry_interval = timedelta(minutes=max(1, retry_minutes))

    def wait_before_recurring_retry():
        retry_at = datetime.now() + recurring_retry_interval
        logging.info(
            "Recurring mode: retrying at {}".format(retry_at.strftime("%d.%m.%Y %H:%M"))
        )
        while datetime.now() < retry_at:
            remaining = (retry_at - datetime.now()).total_seconds()
            time.sleep(min(remaining, 1800))

    while True:
        try:
            enroller = build_enroller()
            enroller.enroll()
        except Exception as e:
            if not args.recurring:
                raise
            logging.error(
                "Enrollment cycle failed (lesson cancelled or unavailable?): {}. "
                "Keeping container alive.".format(e)
            )
            wait_before_recurring_retry()
            continue

        if not args.recurring:
            break

        next_cycle = enroller.lesson_start + timedelta(days=1)
        if next_cycle <= datetime.now():
            wait_before_recurring_retry()
            continue

        logging.info("Wait for next enrollment (recurring event)")
        AsvzEnroller.wait_until(next_cycle)


if __name__ == "__main__":
    main()
