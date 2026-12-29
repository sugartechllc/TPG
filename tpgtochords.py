#! /usr/local/bin/python3
"""
Read tpg sensors (ina219, bme280 and tpg), and send to CHORDS.
"""

# pylint: disable=C0103

import time
import sys
import json
import termios

from ina219 import INA219
from ina219 import DeviceRangeError
import bme280
import tpg
import iwconfig
import pychords.tochords as tochords

SHUNT_OHMS = 0.1
MAX_EXPECTED_AMPS = 0.2

# Create and configure the ina219 device
OSError
ina = INA219(SHUNT_OHMS, MAX_EXPECTED_AMPS)
try:
    ina.configure(ina.RANGE_16V)
except OSError as e:
    msg = "Unable to communicate with INA219: " + str(e)
    print(msg)

# Create the BME280 device
bme280 = bme280.bme280()

# A test config to be used in the absence of a configuration file
test_config = """
{
    "chords": {
        "skey":    "secret_key",
        "host":    "chords_host.com",
        "enabled": true,
        "inst_id": "1",
        "test":    true,
        "sleep_secs": 5
    },
    "tpg": {
        "device":        "/dev/cu.usbserial",
        "baud":          115200,
        "station_name":  "Site 1",
        "auto_time":     "00:00:00",
        "auto_interval": "00:00:15",
        "avg_time":      "1.0"
    }
}
"""

def make_chords_vars(old_hash, replace_keys):
    """
    Rename the keys in a hash. If an old key does not
    exist in the new_keys, remove it.
    """
    new_hash = {}
    for old_key, old_val in old_hash.items():
        if old_key in replace_keys:
            new_hash[replace_keys[old_key]] = old_val

    # The chords library wants the vars in a separate dict
    new_hash = {"vars": new_hash}
    return new_hash


def timestamp():
    """
    Return an ISO formated current timestamp
    """
    t = time.gmtime()
    ts = "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z".format(t[0], t[1], t[2], t[3], t[4], t[5])
    return ts

def read_ina():
    """
    Read and return a hash of ina219 values
    """
    retval = {}
    retval["busv_V"] = "{:.2f}".format(ina.voltage())
    try:
        retval["i_mA"] = "{:.2f}".format(ina.current())
        net_pwr = ina.power()
        shunt_v = ina.shunt_voltage()
        if shunt_v < 0.0:
            net_pwr = -net_pwr
        retval["pwr_mW"] = "{:.2f}".format(net_pwr)
        retval["v_mV"] = "{:.2f}".format(shunt_v)
    except DeviceRangeError as e:
        # Current out of device range with specified shunt resister
        print("INA219 device out of range:" + str(e))
    return retval

def get_iw():
    """
    Return iwconfig values that we want to send on to CHORDS.
    Possible returned hash values are "sig_dbm".
    """
    iw = iwconfig.iwconfig()
    iwvars = {}
    if "sig_dbm" in iw.keys():
        iwvars["sig_dbm"] = iw["sig_dbm"]
    return iwvars

def get_bme280():
    """
    Get a bme280 reading. Translate hash names into
    CHORDS shortnames.
    """
    bme = bme280.reading()
    bme['tpg_pres_mb'] = bme.pop('pres_mb')
    bme['tpg_temp_c'] = bme.pop('temp_C')
    bme['tpg_rh'] = bme.pop('rh')
    return bme

if __name__ == '__main__':


    new_keys = {
        'time': 'at',
        'precip': 'precip',
        'bucket': 'bucket',
        'rate': 'rate',
        'temperature': 'temp',
        'batt': 'battv'
    }

    print("Starting", sys.argv)

    if len(sys.argv) > 2:
        print("Usage:", sys.argv[0], "[config_file]")
        sys.exit(1)

    if len(sys.argv) == 1:
        config = json.loads(test_config)
    else:
        config = json.loads(open(sys.argv[1]).read())

    # Extract some useful config values
    host = config["chords"]["host"]
    chords_options = {
        "inst_id": config["chords"]["inst_id"],
        "test": config["chords"]["test"],
    }
    if "skey" in config["chords"]:
        chords_options["skey"] = config["chords"]["skey"]
    if ("api_email" in config["chords"]) and ("api_key" in config["chords"]):
        chords_options["api_email"] = config["chords"]["api_email"]
        chords_options["api_key"] = config["chords"]["api_key"]

    if "sleep_secs" in config["chords"]:
        sleep_secs = config["chords"]["sleep_secs"]
    else:
        sleep_secs = 5

    # Start the CHORDS sender thread
    tochords.startSender()

    tpg_options = {"device": config["tpg"]["device"]}
    if "baud" in config["tpg"]:
        tpg_options["baud"] = config["tpg"]["baud"]

    # The tpg connection. None when the serial port needs to be (re)opened.
    gauge = None

    while True:
        # Get the tpg reading. If the serial port fails, carry on without the
        # tpg values, and try to reopen the port on the next pass.
        tpg_data = {}
        try:
            if gauge is None:
                gauge = tpg.TPG(**tpg_options)
            tpg_data = gauge.reading()
        except (OSError, termios.error) as e:
            # serial.SerialException is an OSError, but pyserial can also
            # let termios.error through when the device disappears.
            print("Unable to get reading from TPG: " + str(e))
            if gauge is not None:
                gauge.close()
                gauge = None

        # Make a chords variable dict to send to chords
        chords_record = make_chords_vars(tpg_data, new_keys)

        # Use the system time if the tpg did not provide one
        if "at" not in chords_record["vars"]:
            chords_record["vars"]["at"] = timestamp()

        # Add in other variables

        # Get iwconfig details
        iw_vars = get_iw()
        chords_record["vars"].update(iw_vars)

        # Get the BME280 reading
        bme_vars = get_bme280()
        chords_record["vars"].update(bme_vars)

        # Get the ina219 reading
        try:
            ina_vars = read_ina()
            chords_record["vars"].update(ina_vars)
        except OSError as e:
            msg = "Unable to get reading from INA219: " + str(e)
            print (msg)

        # Merge in the chords options
        chords_record.update(chords_options)

        # create the chords uri
        uri = tochords.buildURI(host, chords_record)
        # Send it to chords
        tochords.submitURI(uri, 10*24*60)

        # Flush the outputs
        sys.stdout.flush()
        sys.stderr.flush()

        # Sleep until the next measurement time
        time.sleep(sleep_secs)
